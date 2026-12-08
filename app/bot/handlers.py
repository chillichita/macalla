import asyncio
import logging
import re
import time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import batch, modes, ui, voice
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS, extract_links, is_unsupported
from app.bot.messages import (
    GREETINGS,
    THANKS,
    card_text,
    lang,
    t,
)
from app.config import settings
from app.shared.schemas import ASK_MAX, FINAL_STATUSES

log = logging.getLogger("macalla.bot")
router = Router()
# Everything a user can send without text; service messages are not in the list and get no answer.
MEDIA = {"voice", "video", "document", "sticker", "photo", "live_photo", "paid_media", "animation", "video_note",
         "audio", "location", "venue", "contact", "poll", "dice"}
# Media group id -> whether any part has a link, kept while the answer to the album is pending.
_albums: dict[str, bool] = {}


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


async def _link_reply(api: ApiClient, tg: int, urls: list[str]) -> tuple[str, object, int | None, bool]:
    """Post one link; return the answer, its keyboard, the video whose result replaces it, and whether to go on."""
    url = urls[0]
    try:
        res = await api.post_link(tg, url)
        vid = res["id"]
        if not res.get("duplicate"):
            return t(lang(), "accepted", id=vid), None, vid, True
        if res.get("requeued"):
            return t(lang(), "link_requeued", id=vid), None, vid, True
        if res.get("status") not in FINAL_STATUSES:
            return t(lang(), "link_in_progress", id=vid), None, vid, True
        try:
            v = await api.get_video(tg, vid)
        # The card is a courtesy: the plain status still answers the user.
        except BotApiError:
            text = t(lang(), "link_done" if res["status"] == "done" else "link_error", id=vid)
            return text, ui.video_kb(vid), None, True
        lead = t(lang(), "dup_error" if v.get("status") == "error" else "dup_lead", id=vid)
        return card_text(lang(), v, lead=lead), ui.card_kb(v), None, True
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING,
                "post_link failed: status=%s code=%s", e.status, e.code)
        # A False flag means the rate limit was hit, so the remaining links must not be sent.
        if e.status == 429 or e.code == "rate_limited":
            rest = [u for u in urls if not is_unsupported(u)]
            try:
                await api.defer_links(tg, rest)
            except BotApiError as lost:
                log.warning("links not queued: status=%s code=%s", lost.status, lost.code)
                return t(lang(), _error_key(lost)), None, None, False
            text = t(lang(), "rate_limited", left=len(rest))
            if len(rest) < len(urls):
                text += "\n" + t(lang(), "link_unsupported")
            return text, None, None, False
        return t(lang(), _error_key(e)), None, None, True
    except Exception as e:
        log.error("post_link crashed: %s", type(e).__name__)
        return t(lang(), "err_internal"), None, None, True


async def _one_link(message: Message, api: ApiClient, bot, store, urls: list[str]) -> bool:
    """Handle the first of the links; the others are those that a rate limit would leave unsent."""
    if is_unsupported(urls[0]):
        await ui.try_answer(message, t(lang(), "link_unsupported"))
        return True
    sent = await ui.try_answer(message, t(lang(), "receiving"))
    text, markup, vid, go_on = await _link_reply(api, message.from_user.id, urls)
    if vid is not None:
        await store.forget_msg(message.chat.id, vid)
    shown = await ui.report(message, bot, sent, text, markup)
    if shown and vid is not None:
        await store.set_msg(vid, shown.chat.id, shown.message_id)
    return go_on


async def _answer_text(message: Message, api: ApiClient, bot, state: FSMContext, text: str) -> None:
    """Answer a text without links: an unknown command, thanks, a greeting, or else a search."""
    if text.startswith("/"):
        await message.answer(t(lang(), "unknown_command"), reply_markup=ui.reply_kb())
        return
    words = re.findall(r"\w+", text.lower())
    small_talk = THANKS + GREETINGS
    if len(words) == 1 and words[0] in small_talk:
        key = "thanks_reply" if words[0] in THANKS else "greeting_reply"
        markup = ui.search_word_kb(small_talk.index(words[0]), words[0])
        await message.answer(t(lang(), key), reply_markup=markup)
    # One character over the limit still tells a question that is too long from one that fits.
    elif q := text.strip()[: ASK_MAX + 1]:
        await ui.guard(message, modes.open_results(message, api, state, bot, q))


@router.message(F.text)
async def on_text(message: Message, api: ApiClient, bot, store, state: FSMContext | None = None) -> None:
    text = message.text or getattr(message, "caption", None)
    if not text or not is_allowed(message):
        return
    links = extract_links(text, message.entities or getattr(message, "caption_entities", None))
    if not links:
        if state and await modes.skipping(message, state):
            return
        await _answer_text(message, api, bot, state, text)
        return
    todo, dropped = links[:MAX_LINKS], len(links) - MAX_LINKS
    if len(todo) >= settings.bot_batch_threshold:
        batch.start(bot, api, store, message.from_user.id, message.chat.id, todo)
    else:
        for n in range(len(todo)):
            if not await _one_link(message, api, bot, store, todo[n:]):
                break
    if dropped > 0:
        await message.answer(t(lang(), "dropped", max=MAX_LINKS, dropped=dropped))


async def _media_hint(message: Message, bot, state: FSMContext) -> None:
    m = await modes.get_mode(state)
    if not m or m["kind"] not in modes.TIMEOUT:
        await ui.try_answer(message, t(lang(), "media_hint"), ui.reply_kb())
    elif time.time() > m["deadline"]:
        await modes.expire_input(message, bot, state, m)
    else:
        await ui.try_answer(message, t(lang(), f"{m['kind']}_media", id=m["vid"]), ui.video_kb(m["vid"]))


@router.message(F.content_type.in_(MEDIA))
async def on_media(message: Message, api: ApiClient, bot, store, state: FSMContext) -> None:
    """Take the links of a caption; without any, say what the bot understands, once for a whole album."""
    if not is_allowed(message):
        return
    links = extract_links(message.caption or "", message.caption_entities)
    if not links and message.voice:
        await voice.take(message, api, bot, state, store)
        return
    group = message.media_group_id
    if group is None:
        if links:
            await on_text(message, api, bot, store, state)
        else:
            await _media_hint(message, bot, state)
        return
    # The parts of an album arrive together, and only the first one to get here answers for all of them.
    first = group not in _albums
    _albums[group] = _albums.get(group, False) or bool(links)
    if not first:
        if links:
            await on_text(message, api, bot, store, state)
        return
    try:
        if links:
            await on_text(message, api, bot, store, state)
        await asyncio.sleep(settings.bot_album_wait)
    finally:
        linked = _albums.pop(group)
    if not linked:
        await _media_hint(message, bot, state)
