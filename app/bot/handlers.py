import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import batch, modes, ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS, extract_links, is_unsupported
from app.bot.messages import DEFAULT_LANG, card_text, t
from app.config import settings
from app.shared.schemas import FINAL_STATUSES

log = logging.getLogger("macalla.bot")
router = Router()


def is_allowed(message: Message) -> bool:
    return (
        message.chat.type == "private"
        and message.from_user is not None
        and message.from_user.id in settings.allowed_user_ids
    )


def _error_key(e: BotApiError) -> str:
    if e.code in batch.BAD_LINK:
        return "err_bad_link"
    if e.code == "photo_unsupported":
        return "err_photo"
    if e.code == "resolve_failed":
        return "err_resolve"
    if e.code in ui.UNAVAILABLE or (e.status >= 500 and e.code == "unknown"):
        return "err_unavailable"
    return "err_internal"


@router.message(Command("start"))
async def on_start(message: Message, api: ApiClient, state: FSMContext) -> None:
    if not is_allowed(message):
        return
    await modes.end_mode(state)
    try:
        total = (await api.list_videos(message.from_user.id, 1)).get("total", 0)
    # The home screen must work with the API down.
    except Exception as e:
        log.warning("home total failed: %s", type(e).__name__)
        total = 0
    await message.answer(ui.home_text(total), reply_markup=ui.reply_kb())


@router.message(Command("help"))
async def on_help(message: Message) -> None:
    if is_allowed(message):
        await ui.send_help(message)


async def _link_reply(api: ApiClient, tg: int, url: str, left: int) -> tuple[str, object, int | None, bool]:
    """Post one link; return the answer, its keyboard, the video whose result replaces it, and whether to go on."""
    try:
        res = await api.post_link(tg, url)
        vid = res["id"]
        if not res.get("duplicate"):
            return t(DEFAULT_LANG, "accepted", id=vid), None, vid, True
        if res.get("requeued"):
            return t(DEFAULT_LANG, "link_requeued", id=vid), None, vid, True
        if res.get("status") not in FINAL_STATUSES:
            return t(DEFAULT_LANG, "link_in_progress", id=vid), None, vid, True
        try:
            v = await api.get_video(tg, vid)
        # The card is a courtesy: the plain status still answers the user.
        except BotApiError:
            text = t(DEFAULT_LANG, "link_done" if res["status"] == "done" else "link_error", id=vid)
            return text, ui.video_kb(vid), None, True
        lead = t(DEFAULT_LANG, "dup_error" if v.get("status") == "error" else "dup_lead", id=vid)
        return card_text(DEFAULT_LANG, v, lead=lead), ui.card_kb(v), None, True
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING,
                "post_link failed: status=%s code=%s", e.status, e.code)
        # A False flag means the rate limit was hit, so the remaining links must not be sent.
        if e.status == 429 or e.code == "rate_limited":
            return t(DEFAULT_LANG, "rate_limited", seconds=e.retry_after or 60, left=left), None, None, False
        return t(DEFAULT_LANG, _error_key(e)), None, None, True
    except Exception as e:
        log.error("post_link crashed: %s", type(e).__name__)
        return t(DEFAULT_LANG, "err_internal"), None, None, True


async def _one_link(message: Message, api: ApiClient, bot, store, url: str, left: int) -> bool:
    if is_unsupported(url):
        await ui.try_answer(message, t(DEFAULT_LANG, "link_unsupported"))
        return True
    sent = await ui.try_answer(message, t(DEFAULT_LANG, "receiving"))
    text, markup, vid, go_on = await _link_reply(api, message.from_user.id, url, left)
    shown = await ui.report(message, bot, sent, text, markup)
    if shown and vid is not None:
        await store.set_msg(vid, shown.chat.id, shown.message_id)
    return go_on


@router.message(F.text | F.caption)
async def on_text(message: Message, api: ApiClient, bot, store, state: FSMContext | None = None) -> None:
    text = message.text or getattr(message, "caption", None)
    if not text or not is_allowed(message):
        return
    links = extract_links(text, message.entities or getattr(message, "caption_entities", None))
    if not links:
        if state and await modes.skipping(message, state):
            return
        if text.startswith("/"):
            await message.answer(t(DEFAULT_LANG, "unknown_command"), reply_markup=ui.reply_kb())
        else:
            await ui.send_help(message)
        return
    todo, dropped = links[:MAX_LINKS], len(links) - MAX_LINKS
    if len(todo) >= settings.bot_batch_threshold:
        batch.start(bot, api, store, message.from_user.id, message.chat.id, todo)
    else:
        for n, url in enumerate(todo):
            if not await _one_link(message, api, bot, store, url, len(todo) - n):
                break
    if dropped > 0:
        await message.answer(t(DEFAULT_LANG, "dropped", max=MAX_LINKS, dropped=dropped))
