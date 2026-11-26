"""Telegram handlers (step 1.5-A): whitelist, link intake. Texts live in app.bot.messages."""
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import batch, callbacks, ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS, extract_links, is_unsupported
from app.bot.messages import card_text, t
from app.config import settings

log = logging.getLogger("macalla.bot")
router = Router()
LANG = "ru"  # shortcut: users.language is not read (no API field); interface language from Telegram is planned after 1.6

_BAD_LINK = {"invalid_url", "host_not_allowed", "unresolved_link"}
_UNAVAILABLE = {"queue_unavailable", "rate_limiter_unavailable", "api_unavailable"}


def is_allowed(message: Message) -> bool:
    return (
        message.chat.type == "private"
        and message.from_user is not None
        and message.from_user.id in settings.allowed_user_ids
    )


def _error_key(e: BotApiError) -> str:
    if e.code in _BAD_LINK:
        return "err_bad_link"
    if e.code == "resolve_failed":
        return "err_resolve"
    if e.code in _UNAVAILABLE or (e.status >= 500 and e.code == "unknown"):
        return "err_unavailable"
    return "err_internal"


@router.message(Command("start"))
async def on_start(message: Message, api: ApiClient, state: FSMContext | None = None) -> None:
    if not is_allowed(message):
        return
    if state is not None:
        await callbacks.end_mode(state)
    try:
        total = await callbacks.total_records(api, message.from_user.id)
    except Exception as e:  # the home screen must work with the API down
        log.warning("home total failed: %s", type(e).__name__)
        total = 0
    await message.answer(ui.home_text(total), reply_markup=ui.home_kb())


@router.message(Command("help"))
async def on_help(message: Message) -> None:
    if is_allowed(message):
        await message.answer(t(LANG, "help"))


async def _accepted(message: Message, store, text: str, vid: int, markup=None) -> None:
    sent = await message.answer(text, reply_markup=markup)
    if store is not None:
        await store.set_msg(vid, sent.chat.id, sent.message_id)  # the finished card replaces this message


async def _one_link(message: Message, api: ApiClient, store, url: str, left: int) -> bool:
    """Answers for one link with its own message. False = rate limit hit: stop sending the rest."""
    tg = message.from_user.id
    if is_unsupported(url):
        await message.answer(t(LANG, "link_unsupported"))
        return True
    try:
        res = await api.post_link(tg, url)
        vid = res["id"]
        if not res.get("duplicate"):
            await _accepted(message, store, t(LANG, "accepted", id=vid), vid)
        elif res.get("requeued"):
            await _accepted(message, store, t(LANG, "link_requeued", id=vid), vid)
        elif res.get("status") in ("done", "error"):
            try:
                v = await api.get_video(tg, vid)
                await message.answer(card_text(LANG, v, lead=t(LANG, "dup_lead", id=vid)), reply_markup=ui.card_kb(v))
            except BotApiError:  # the card is a courtesy: the plain status still answers the question
                await message.answer(t(LANG, "link_done" if res["status"] == "done" else "link_error", id=vid))
        else:
            await _accepted(message, store, t(LANG, "link_in_progress", id=vid), vid)
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING,
                "post_link failed: status=%s code=%s", e.status, e.code)  # 4xx auth = misconfigured key/whitelist
        if e.status == 429 or e.code == "rate_limited":
            await message.answer(t(LANG, "rate_limited", seconds=e.retry_after or 60, left=left))
            return False
        await message.answer(t(LANG, _error_key(e)))
    except Exception as e:  # one bad link must not drop the rest
        log.error("post_link crashed: %s", type(e).__name__)
        await message.answer(t(LANG, "err_internal"))
    return True


@router.message(F.text | F.caption)
async def on_text(message: Message, api: ApiClient, bot=None, store=None) -> None:
    text = message.text or getattr(message, "caption", None)  # a link under a photo or video counts too
    if not text or not is_allowed(message):
        return
    links = extract_links(text, message.entities or getattr(message, "caption_entities", None))
    if not links:
        await message.answer(t(LANG, "help"))
        return
    todo, dropped = links[:MAX_LINKS], len(links) - MAX_LINKS
    if store is not None and len(todo) >= settings.bot_batch_threshold:
        batch.start(bot or message.bot, api, store, message.from_user.id, message.chat.id, todo)
    else:
        for n, url in enumerate(todo):
            if not await _one_link(message, api, store, url, len(todo) - n):
                break
    if dropped > 0:
        await message.answer(t(LANG, "dropped", max=MAX_LINKS, dropped=dropped))
