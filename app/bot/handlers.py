import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import batch, callbacks, modes, ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS, extract_links, is_unsupported
from app.bot.messages import DEFAULT_LANG, card_text, t
from app.config import settings
from app.shared.schemas import FINAL_STATUSES

log = logging.getLogger("macalla.bot")
router = Router()

UNAVAILABLE = {"queue_unavailable", "rate_limiter_unavailable", "api_unavailable"}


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
    if e.code in UNAVAILABLE or (e.status >= 500 and e.code == "unknown"):
        return "err_unavailable"
    return "err_internal"


@router.message(Command("start"))
async def on_start(message: Message, api: ApiClient, state: FSMContext) -> None:
    if not is_allowed(message):
        return
    await modes.end_mode(state)
    try:
        total = await callbacks.total_records(api, message.from_user.id)
    # The home screen must work with the API down.
    except Exception as e:
        log.warning("home total failed: %s", type(e).__name__)
        total = 0
    await message.answer(ui.home_text(total), reply_markup=ui.home_kb())


@router.message(Command("help"))
async def on_help(message: Message) -> None:
    if is_allowed(message):
        await message.answer(t(DEFAULT_LANG, "help"))


async def _accepted(message: Message, store, text: str, vid: int) -> None:
    sent = await message.answer(text)
    await store.set_msg(vid, sent.chat.id, sent.message_id)


# A False result means the rate limit was hit, so the remaining links must not be sent.
async def _one_link(message: Message, api: ApiClient, store, url: str, left: int) -> bool:
    tg = message.from_user.id
    if is_unsupported(url):
        await message.answer(t(DEFAULT_LANG, "link_unsupported"))
        return True
    try:
        res = await api.post_link(tg, url)
        vid = res["id"]
        if not res.get("duplicate"):
            await _accepted(message, store, t(DEFAULT_LANG, "accepted", id=vid), vid)
        elif res.get("requeued"):
            await _accepted(message, store, t(DEFAULT_LANG, "link_requeued", id=vid), vid)
        elif res.get("status") in FINAL_STATUSES:
            try:
                v = await api.get_video(tg, vid)
                await message.answer(card_text(DEFAULT_LANG, v, lead=t(DEFAULT_LANG, "dup_lead", id=vid)), reply_markup=ui.card_kb(v))
            # The card is a courtesy: the plain status still answers the user.
            except BotApiError:
                await message.answer(t(DEFAULT_LANG, "link_done" if res["status"] == "done" else "link_error", id=vid))
        else:
            await _accepted(message, store, t(DEFAULT_LANG, "link_in_progress", id=vid), vid)
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING,
                "post_link failed: status=%s code=%s", e.status, e.code)
        if e.status == 429 or e.code == "rate_limited":
            await message.answer(t(DEFAULT_LANG, "rate_limited", seconds=e.retry_after or 60, left=left))
            return False
        await message.answer(t(DEFAULT_LANG, _error_key(e)))
    except Exception as e:
        log.error("post_link crashed: %s", type(e).__name__)
        await message.answer(t(DEFAULT_LANG, "err_internal"))
    return True


@router.message(F.text | F.caption)
async def on_text(message: Message, api: ApiClient, bot, store) -> None:
    text = message.text or getattr(message, "caption", None)
    if not text or not is_allowed(message):
        return
    links = extract_links(text, message.entities or getattr(message, "caption_entities", None))
    if not links:
        await message.answer(t(DEFAULT_LANG, "help"))
        return
    todo, dropped = links[:MAX_LINKS], len(links) - MAX_LINKS
    if len(todo) >= settings.bot_batch_threshold:
        batch.start(bot, api, store, message.from_user.id, message.chat.id, todo)
    else:
        for n, url in enumerate(todo):
            if not await _one_link(message, api, store, url, len(todo) - n):
                break
    if dropped > 0:
        await message.answer(t(DEFAULT_LANG, "dropped", max=MAX_LINKS, dropped=dropped))
