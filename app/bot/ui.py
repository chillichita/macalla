import asyncio
import logging
import time
from urllib.parse import quote

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CopyTextButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from aiogram.types import InlineKeyboardButton as Btn

from app.bot.api_client import BotApiError
from app.bot.links import MAX_LINKS
from app.bot.messages import (
    CARD_MAX,
    Raw,
    can_retry,
    card_text,
    cut,
    display_title,
    esc,
    hashtag,
    lang,
    t,
    tag_names,
    tg_len,
)
from app.config import settings
from app.shared.schemas import LANGUAGES
from app.shared.summary import without_label

log = logging.getLogger("macalla.bot")
MAX_TAG_BUTTONS = 30
# Telegram shows at most this many characters on a button without cutting it on a phone.
LABEL_MAX = 20
# Remembered note screens, cards and result messages per user, the oldest dropped first.
MAX_VIEWS = 10
# The bottom buttons send their label as an ordinary text message.
# A keyboard in the chat may be in the other language, so both are understood.
MENU_ARCHIVE = tuple(t(code, "btn_archive") for code in LANGUAGES)
MENU_TAGS = tuple(t(code, "btn_by_tags") for code in LANGUAGES)
# A keyboard sent by an earlier version stays in the chat with this button until a new one replaces it.
MENU_FIND = tuple(t(code, "btn_find") for code in LANGUAGES)
# The position of a prompt here is the "i" of the "write again" button.
ASKS = ("note_ask", "note_append", "note_replace", "tag_ask", "ask_ask")
# The position is the "i" of the Cancel button; the first three are what buttons already in chats carry.
CANCELS = ("note_ask", "tag_ask", "search", "note_append", "note_replace", "ask_ask")
UNAVAILABLE = {"queue_unavailable", "rate_limiter_unavailable", "api_unavailable"}


# Telegram limits callback_data to 64 bytes: a is the action, v a video id, i a tag index, result offset or note version.
# Changed from "m" with the numbering: an old button must never reach the video that now has its number.
class Cb(CallbackData, prefix="n"):

    a: str
    v: int = 0
    i: int = 0


def button(text: str, **cb) -> Btn:
    return Btn(text=text, callback_data=Cb(**cb).pack())


def text_button(key: str, **cb) -> Btn:
    return button(t(lang(), key), **cb)


def keyboard(*rows: list[Btn]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


def share_kb(v: dict, *, back: bool = False) -> InlineKeyboardMarkup:
    url = v["url"]
    return keyboard([Btn(text=t(lang(), "btn_share_tg"), url=f"https://t.me/share/url?url={quote(url, safe='')}")],
                    [Btn(text=t(lang(), "btn_copy_link"), copy_text=CopyTextButton(text=url))],
                    [text_button("btn_back", a="nd", v=v["id"])],
                    [text_button("btn_to_results", a="bk")] if back else [])


def card_kb(v: dict, *, back: bool = False) -> InlineKeyboardMarkup:
    vid, status = v["id"], v.get("status")
    label = "btn_instagram" if v.get("source") == "instagram" else "btn_tiktok"
    original = [Btn(text=t(lang(), label), url=v["url"])] if v.get("url") else []
    share = [text_button("btn_share", a="sh", v=vid)] if v.get("url") else []
    if status == "done":
        rows = [
            ([text_button("btn_text", a="tv", v=vid)] if v.get("transcript") else []) + original,
            [button(t(lang(), "btn_tags", n=len(tag_names(v))), a="tg", v=vid), text_button("btn_note", a="nt", v=vid)],
            share + [text_button("btn_delete", a="dl", v=vid)],
        ]
    elif status == "error":
        rows = [([text_button("btn_retry", a="rt", v=vid)] if can_retry(v) else []) + original, share + [text_button("btn_delete", a="dl", v=vid)]]
    else:
        rows = [original, share]
    return keyboard(*rows, [text_button("btn_to_results", a="bk")] if back else [])


def tags_text(v: dict) -> str:
    names = tag_names(v)
    tags = " ".join(esc(hashtag(x)) for x in names) if names else t(lang(), "tags_empty")
    return t(lang(), "tags_screen", id=v["id"], tags=Raw(tags))


def tags_kb(v: dict) -> InlineKeyboardMarkup:
    vid = v["id"]
    top = [text_button("btn_add_tag", a="ta", v=vid)] + ([text_button("btn_remove_tag", a="tm", v=vid)] if tag_names(v) else [])
    return keyboard(top, [text_button("btn_done", a="td", v=vid)])


def _tag_label(key: str, name: str) -> str:
    room = LABEL_MAX - len(t(lang(), key, tag=""))
    return t(lang(), key, tag=Raw(cut(name, room, rstrip=False)))


def remove_kb(vid: int, names: list[str], active: set[str], removed: int | None = None) -> InlineKeyboardMarkup:
    """names is the list fixed when the subscreen opened, so that an index in callback_data keeps its tag."""
    btns = [button(_tag_label("btn_tag_x", n), a="tx", v=vid, i=i)
            for i, n in enumerate(names[:MAX_TAG_BUTTONS]) if n in active]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    if removed is not None:
        rows.append([button(_tag_label("btn_restore_tag", names[removed]), a="tr", v=vid, i=removed)])
    return keyboard(*rows, [text_button("btn_back", a="tg", v=vid)])


def _head_utf16(text: str, n: int) -> str:
    # A cut inside a surrogate pair leaves half a character, which errors="ignore" drops.
    return text.encode("utf-16-le")[: n * 2].decode("utf-16-le", errors="ignore")


def note_overflows(v: dict) -> bool:
    caption = t(lang(), "note_caption", id=v["id"])
    return tg_len(caption) + 1 + tg_len(v.get("user_note") or "") > CARD_MAX


def note_text(v: dict) -> str:
    note, vid = v.get("user_note"), v["id"]
    if not note:
        return t(lang(), "note_screen_empty", id=vid)
    if note_overflows(v):
        room = CARD_MAX - tg_len(t(lang(), "note_caption", id=vid)) - 2
        note = _head_utf16(note, room) + "…"
    return t(lang(), "note_screen", id=vid, note=note)


def note_kb(v: dict) -> InlineKeyboardMarkup:
    vid = v["id"]
    done = text_button("btn_done", a="nd", v=vid)
    if not v.get("user_note"):
        return keyboard([text_button("btn_note_add", a="nw", v=vid), done])
    return keyboard([text_button("btn_append", a="na", v=vid), text_button("btn_replace", a="nw", v=vid)],
               [text_button("btn_erase", a="ne", v=vid), done])


def _to_video(vid: int) -> list[Btn]:
    return [button(t(lang(), "btn_to_video", id=vid), a="kv", v=vid)]


def video_kb(vid: int) -> InlineKeyboardMarkup | None:
    """The way to the card, for a message about a video that does not show it; None for one about no video."""
    return keyboard(_to_video(vid)) if vid else None


def again_kb(vid: int, ask: str) -> InlineKeyboardMarkup:
    # A question belongs to no video.
    return keyboard([text_button("btn_write_again", a="ag", v=vid, i=ASKS.index(ask))], _to_video(vid) if vid else [])


def restore_kb(vid: int, ver: int | None) -> InlineKeyboardMarkup:
    return keyboard([] if ver is None else [text_button("btn_restore_note", a="nu", v=vid, i=ver)], _to_video(vid))


def cancel_kb(vid: int, ask: str) -> InlineKeyboardMarkup:
    return keyboard([text_button("btn_cancel", a="cx", v=vid, i=CANCELS.index(ask))])


def delete_kb(vid: int) -> InlineKeyboardMarkup:
    danger = Btn(text=t(lang(), "btn_delete"), callback_data=Cb(a="dy", v=vid).pack(), style="danger")
    return keyboard([text_button("btn_cancel", a="dn", v=vid), danger])


def reply_kb() -> ReplyKeyboardMarkup:
    row = [KeyboardButton(text=t(lang(), "btn_archive")), KeyboardButton(text=t(lang(), "btn_by_tags"))]
    return ReplyKeyboardMarkup(keyboard=[row], resize_keyboard=True, is_persistent=True,
                               input_field_placeholder=t(lang(), "input_placeholder"))


async def send_help(message: Message) -> None:
    await message.answer(t(lang(), "help"), reply_markup=reply_kb())


def search_word_kb(i: int, word: str) -> InlineKeyboardMarkup:
    return keyboard([button(t(lang(), "label_search_word", word=Raw(word)), a="sw", i=i)])


def gone_kb(back: bool) -> InlineKeyboardMarkup:
    return keyboard([text_button("btn_to_results", a="bk") if back else text_button("btn_archive", a="ar")])


def numbers_kb(ids: list[int]) -> InlineKeyboardMarkup | None:
    btns = [button(f"#{i}", a="bo", v=i) for i in ids]
    return keyboard(*[btns[n : n + 5] for n in range(0, len(btns), 5)]) if btns else None


def home_text(total: int) -> str:
    meta = t(lang(), "home_meta", n=total) if total else t(lang(), "home_meta_empty")
    return t(lang(), "start", max=MAX_LINKS, meta=Raw(meta))


def find_text() -> str:
    return t(lang(), "find_prompt") + "\n" + t(lang(), "find_meta")


def delete_text(v: dict) -> str:
    summary = without_label(v.get("ai_summary") or "")
    preview = cut(summary or display_title(lang(), v) or "", 90, collapse=True)
    n = len(v.get("ai_tags") or []) + len(v.get("user_tags") or [])
    return t(lang(), "delete_preview", id=v["id"], preview=preview, tags=n,
             note=Raw(t(lang(), "note_yes" if v.get("user_note") else "note_no")))


def not_ready(v: dict) -> str | None:
    """Return why a note or tags cannot be changed yet; an early change would switch off the automatic tags."""
    if v.get("status") == "done":
        return None
    return t(lang(), "cmd_not_ready_error" if v.get("status") == "error" else "cmd_not_ready", id=v["id"])


def error_text(e: BotApiError, vid: int = 0) -> str:
    """Return the answer to a failed button or command; link intake has its own texts."""
    if e.code == "not_found":
        return t(lang(), "cmd_not_found", id=vid)
    if e.code == "retry_limit":
        return t(lang(), "toast_retry_limit")
    if e.code == "not_retryable":
        return t(lang(), "cmd_not_retryable", id=vid)
    if e.code in ("invalid_tags", "empty_patch"):
        return t(lang(), "cmd_invalid_tags")
    if e.code == "invalid_request":
        return t(lang(), "cmd_bad_query")
    if e.status == 429 or e.code == "rate_limited":
        return t(lang(), "cmd_rate_limited", seconds=e.retry_after or 60)
    if e.status == 0 or e.status >= 500 or e.code in UNAVAILABLE:
        return t(lang(), "err_retry")
    return t(lang(), "err_internal")


async def guard(message: Message, coro, vid: int = 0) -> None:
    """Run a command's work and answer its failure in a new message."""
    try:
        await coro
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "command failed: status=%s code=%s", e.status, e.code)
        await message.answer(error_text(e, vid), reply_markup=video_kb(vid) if e.code == "not_retryable" else None)
    except Exception as e:
        log.error("command crashed: %s", type(e).__name__)
        await message.answer(t(lang(), "err_internal"))


def progress_bar(k: int, n: int, width: int = 7) -> str:
    full = round(width * k / n) if n else 0
    return "▓" * full + "░" * (width - full)


_last_edit: dict[tuple[int, int], float] = {}


async def edit(bot, chat_id: int, message_id: int, text: str, markup=None, *, sleep=asyncio.sleep, clock=time.monotonic) -> bool:
    """Edit a message, throttled per message; return False if Telegram refuses, except for "not modified"."""
    key = (chat_id, message_id)
    now = clock()
    slot = max(now, _last_edit.get(key, float("-inf")) + settings.bot_edit_interval)
    if len(_last_edit) > 2000:
        _last_edit.clear()
    # Reserve the slot before sleeping, so that a concurrent edit takes the next one.
    _last_edit[key] = slot
    if slot > now:
        await sleep(slot - now)
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML", reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" in str(e):
            return True
        return False
    return True


async def edit_markup(bot, chat_id: int, message_id: int, markup) -> None:
    try:
        await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=markup)
    # Buttons are a convenience: an unchanged or missing message must not undo the work around this call.
    except TelegramAPIError as e:
        log.info("markup edit failed: %s", type(e).__name__)


async def try_edit(bot, chat_id: int, message_id: int, text: str, markup=None) -> bool:
    """Like edit(), but False for any Telegram failure, so that finished work is never reported as failed."""
    try:
        return await edit(bot, chat_id, message_id, text, markup)
    except TelegramAPIError as e:
        log.warning("edit failed: %s", type(e).__name__)
        return False


async def try_answer(message: Message, text: str, markup=None) -> Message | None:
    try:
        return await message.answer(text, reply_markup=markup)
    except TelegramAPIError as e:
        log.warning("answer failed: %s", type(e).__name__)
        return None


async def report(message: Message, bot, status: Message | None, text: str, markup=None) -> Message | None:
    """Put an outcome into the status message, or else into a new one; return the message that stands for it."""
    if status and await try_edit(bot, status.chat.id, status.message_id, text, markup):
        return status
    return await try_answer(message, text, markup) or status


async def show_card(bot, chat: int, msg: int, v: dict, *, back=False) -> None:
    await edit(bot, chat, msg, card_text(lang(), v), card_kb(v, back=back))


async def _views(state: FSMContext) -> dict:
    return (await state.get_data()).get("views") or {}


# A view is the message that shows a video's note screen or its card, so that a later change can redraw it.
async def remember_view(state: FSMContext, vid: int, chat: int, msg: int, view: str) -> None:
    views = {k: x for k, x in (await _views(state)).items() if k != str(vid) and x[:2] != [chat, msg]}
    views[str(vid)] = [chat, msg, view]
    await state.update_data(views=dict(list(views.items())[-MAX_VIEWS:]))


async def forget_view(state: FSMContext, chat: int, msg: int) -> None:
    views = await _views(state)
    kept = {k: x for k, x in views.items() if x[:2] != [chat, msg]}
    if len(kept) != len(views):
        await state.update_data(views=kept)


async def redraw_view(bot, state: FSMContext, v: dict) -> None:
    entry = (await _views(state)).get(str(v["id"]))
    if not entry:
        return
    chat, msg, view = entry
    if view == "note":
        await try_edit(bot, chat, msg, note_text(v), note_kb(v))
    else:
        back = await from_results(state, chat, msg)
        await try_edit(bot, chat, msg, card_text(lang(), v), card_kb(v, back=back))


# A message that has shown results keeps its way back while it shows a card or the deleted notice.
async def from_results(state: FSMContext, chat: int, msg: int) -> bool:
    return [chat, msg] in ((await state.get_data()).get("from_results") or [])


async def remember_results(state: FSMContext, chat: int, msg: int) -> None:
    await forget_results(state, chat, msg)
    kept = (await state.get_data())["from_results"]
    await state.update_data(from_results=[*kept, [chat, msg]][-MAX_VIEWS:])


async def forget_results(state: FSMContext, chat: int, msg: int) -> None:
    kept = [x for x in (await state.get_data()).get("from_results") or [] if x != [chat, msg]]
    await state.update_data(from_results=kept)
