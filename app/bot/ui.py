import asyncio
import logging
import re
import time

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardButton as Btn
from aiogram.types import (
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS
from app.bot.messages import (
    CARD_MAX,
    DEFAULT_LANG,
    Raw,
    can_retry,
    card_text,
    cut,
    esc,
    hashtag,
    short_reason,
    t,
    tag_names,
    tg_len,
)
from app.config import settings

log = logging.getLogger("macalla.bot")
PAGE = 5
MAX_TAG_BUTTONS = 30
# Telegram shows at most this many characters on a button without cutting it on a phone.
LABEL_MAX = 20
# Remembered note screens, cards and result messages per user, the oldest dropped first.
MAX_VIEWS = 10
# The bottom buttons send their label as an ordinary text message.
MENU_ARCHIVE, MENU_FIND = t(DEFAULT_LANG, "btn_archive"), t(DEFAULT_LANG, "btn_find")
# The position of a prompt here is the "i" of the "write again" button.
ASKS = ("note_ask", "note_append", "note_replace", "tag_ask")
# The position is the "i" of the Cancel button; the first three are what buttons already in chats carry.
CANCELS = ("note_ask", "tag_ask", "search", "note_append", "note_replace")
UNAVAILABLE = {"queue_unavailable", "rate_limiter_unavailable", "api_unavailable"}


# Telegram limits callback_data to 64 bytes: a is the action, v a video id, i a tag index, result offset or note version.
class Cb(CallbackData, prefix="m"):

    a: str
    v: int = 0
    i: int = 0


def _btn(text: str, **cb) -> Btn:
    return Btn(text=text, callback_data=Cb(**cb).pack())


def _b(key: str, **cb) -> Btn:
    return _btn(t(DEFAULT_LANG, key), **cb)


def _kb(*rows: list[Btn]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


def card_kb(v: dict, *, back: bool = False) -> InlineKeyboardMarkup:
    vid, status = v["id"], v.get("status")
    tiktok = [Btn(text=t(DEFAULT_LANG, "btn_tiktok"), url=v["url"])] if v.get("url") else []
    if status == "done":
        rows = [
            ([_b("btn_text", a="tv", v=vid)] if v.get("transcript") else []) + tiktok,
            [_btn(t(DEFAULT_LANG, "btn_tags", n=len(tag_names(v))), a="tg", v=vid), _b("btn_note", a="nt", v=vid)],
            [_b("btn_delete", a="dl", v=vid)],
        ]
    elif status == "error":
        rows = [([_b("btn_retry", a="rt", v=vid)] if can_retry(v) else []) + tiktok, [_b("btn_delete", a="dl", v=vid)]]
    else:
        rows = [tiktok]
    return _kb(*rows, [_b("btn_to_results", a="bk")] if back else [])


def tags_text(v: dict) -> str:
    names = tag_names(v)
    tags = " ".join(esc(hashtag(x)) for x in names) if names else t(DEFAULT_LANG, "tags_empty")
    return t(DEFAULT_LANG, "tags_screen", id=v["id"], tags=Raw(tags))


def tags_kb(v: dict) -> InlineKeyboardMarkup:
    vid = v["id"]
    top = [_b("btn_add_tag", a="ta", v=vid)] + ([_b("btn_remove_tag", a="tm", v=vid)] if tag_names(v) else [])
    return _kb(top, [_b("btn_done", a="td", v=vid)])


def _tag_label(key: str, name: str) -> str:
    room = LABEL_MAX - len(t(DEFAULT_LANG, key, tag=""))
    return t(DEFAULT_LANG, key, tag=Raw(cut(name, room, rstrip=False)))


def remove_kb(vid: int, names: list[str], active: set[str], removed: int | None = None) -> InlineKeyboardMarkup:
    """names is the list fixed when the subscreen opened, so that an index in callback_data keeps its tag."""
    btns = [_btn(_tag_label("btn_tag_x", n), a="tx", v=vid, i=i)
            for i, n in enumerate(names[:MAX_TAG_BUTTONS]) if n in active]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    if removed is not None:
        rows.append([_btn(_tag_label("btn_restore_tag", names[removed]), a="tr", v=vid, i=removed)])
    return _kb(*rows, [_b("btn_back", a="tg", v=vid)])


def _head_utf16(text: str, n: int) -> str:
    # A cut inside a surrogate pair leaves half a character, which errors="ignore" drops.
    return text.encode("utf-16-le")[: n * 2].decode("utf-16-le", errors="ignore")


def note_overflows(v: dict) -> bool:
    caption = t(DEFAULT_LANG, "note_caption", id=v["id"])
    return tg_len(caption) + 1 + tg_len(v.get("user_note") or "") > CARD_MAX


def note_text(v: dict) -> str:
    note, vid = v.get("user_note"), v["id"]
    if not note:
        return t(DEFAULT_LANG, "note_screen_empty", id=vid)
    if note_overflows(v):
        room = CARD_MAX - tg_len(t(DEFAULT_LANG, "note_caption", id=vid)) - 2
        note = _head_utf16(note, room) + "…"
    return t(DEFAULT_LANG, "note_screen", id=vid, note=note)


def note_kb(v: dict) -> InlineKeyboardMarkup:
    vid = v["id"]
    done = _b("btn_done", a="nd", v=vid)
    if not v.get("user_note"):
        return _kb([_b("btn_note_add", a="nw", v=vid), done])
    return _kb([_b("btn_append", a="na", v=vid), _b("btn_replace", a="nw", v=vid)],
               [_b("btn_erase", a="ne", v=vid), done])


def _to_video(vid: int) -> list[Btn]:
    return [_btn(t(DEFAULT_LANG, "btn_to_video", id=vid), a="kv", v=vid)]


def video_kb(vid: int) -> InlineKeyboardMarkup:
    """The way to the card, for a message about a video that does not show it."""
    return _kb(_to_video(vid))


def again_kb(vid: int, ask: str) -> InlineKeyboardMarkup:
    return _kb([_b("btn_write_again", a="ag", v=vid, i=ASKS.index(ask))], _to_video(vid))


def restore_kb(vid: int, ver: int | None) -> InlineKeyboardMarkup:
    return _kb([] if ver is None else [_b("btn_restore_note", a="nu", v=vid, i=ver)], _to_video(vid))


def cancel_kb(vid: int, ask: str) -> InlineKeyboardMarkup:
    return _kb([_b("btn_cancel", a="cx", v=vid, i=CANCELS.index(ask))])


def delete_kb(vid: int) -> InlineKeyboardMarkup:
    danger = Btn(text=t(DEFAULT_LANG, "btn_delete"), callback_data=Cb(a="dy", v=vid).pack(), style="danger")
    return _kb([_b("btn_cancel", a="dn", v=vid), danger])


def reply_kb() -> ReplyKeyboardMarkup:
    row = [KeyboardButton(text=MENU_ARCHIVE), KeyboardButton(text=MENU_FIND)]
    return ReplyKeyboardMarkup(keyboard=[row], resize_keyboard=True, is_persistent=True)


async def send_help(message: Message) -> None:
    await message.answer(t(DEFAULT_LANG, "help"), reply_markup=reply_kb())


def gone_kb(back: bool) -> InlineKeyboardMarkup:
    return _kb([_b("btn_to_results", a="bk") if back else _b("btn_archive", a="ar")])


def numbers_kb(ids: list[int]) -> InlineKeyboardMarkup | None:
    btns = [_btn(f"#{i}", a="bo", v=i) for i in ids]
    return _kb(*[btns[n : n + 5] for n in range(0, len(btns), 5)]) if btns else None


def _filter_row(errors: bool) -> list[Btn]:
    labels = [t(DEFAULT_LANG, "btn_filter_all"), t(DEFAULT_LANG, "btn_filter_errors")]
    return [_btn(t(DEFAULT_LANG, "btn_selected", label=Raw(x)) if i == errors else x, a="fl", i=i) for i, x in enumerate(labels)]


def results_kb(items: list[dict], offset: int, total: int, errors: bool | None, open_id: int | None = None) -> InlineKeyboardMarkup:
    """errors is None for search results, which have no archive filter; open_id is the video a number query names."""
    if errors is not None:
        top = _filter_row(errors)
    elif open_id is not None:
        top = [_btn(t(DEFAULT_LANG, "btn_open_video", id=open_id), a="op", v=open_id)]
    else:
        top = []
    numbers = [_btn(f"#{v['id']}", a="op", v=v["id"]) for v in items]
    flag = int(bool(errors))
    nav = []
    if offset > 0:
        nav.append(_b("btn_prev", a="pg", v=flag, i=max(offset - PAGE, 0)))
    if offset + PAGE < total:
        nav.append(_b("btn_next", a="pg", v=flag, i=offset + PAGE))
    return _kb(top, numbers, nav)


def home_text(total: int) -> str:
    meta = t(DEFAULT_LANG, "home_meta", n=total) if total else t(DEFAULT_LANG, "home_meta_empty")
    return t(DEFAULT_LANG, "start", max=MAX_LINKS, meta=Raw(meta))


def find_text() -> str:
    return t(DEFAULT_LANG, "find_prompt") + "\n" + t(DEFAULT_LANG, "find_meta")


def results_text(items: list[dict], offset: int, total: int, q: str | None, errors: bool = False) -> str:
    if q:
        head = t(DEFAULT_LANG, "results_head_q", q=cut(q, 60, collapse=True), total=total)
    else:
        head = t(DEFAULT_LANG, "results_head_errors" if errors else "results_head_all", total=total)
    lines = [f"<b>{head}</b>"]
    for v in items:
        status, title = v.get("status"), v.get("title")
        if status == "error":
            shown = t(DEFAULT_LANG, "card_error", text=Raw(short_reason(DEFAULT_LANG, v)))
            if title:
                shown += " · " + esc(cut(title, 70, collapse=True))
        else:
            icon = "" if status == "done" else "⏳ "
            shown = icon + esc(cut(title or t(DEFAULT_LANG, "untitled"), 70, collapse=True))
        lines.append(f"\n<b>#{v['id']}</b> {shown}")
        if v.get("ai_summary"):
            lines.append(f"<i>{esc(cut(v['ai_summary'], 90, collapse=True))}</i>")
    lines.append("\n" + t(DEFAULT_LANG, "results_shown", a=offset + 1, b=offset + len(items), total=total))
    return "\n".join(lines)


def delete_text(v: dict) -> str:
    preview = cut(v.get("ai_summary") or v.get("title") or "", 90, collapse=True)
    n = len(v.get("ai_tags") or []) + len(v.get("user_tags") or [])
    return t(DEFAULT_LANG, "delete_preview", id=v["id"], preview=preview, tags=n,
             note=Raw(t(DEFAULT_LANG, "note_yes" if v.get("user_note") else "note_no")))


def not_ready(v: dict) -> str | None:
    """Return why a note or tags cannot be changed yet; an early change would switch off the automatic tags."""
    if v.get("status") == "done":
        return None
    return t(DEFAULT_LANG, "cmd_not_ready_error" if v.get("status") == "error" else "cmd_not_ready", id=v["id"])


def error_text(e: BotApiError, vid: int = 0) -> str:
    """Return the answer to a failed button or command; link intake has its own texts."""
    if e.code == "not_found":
        return t(DEFAULT_LANG, "cmd_not_found", id=vid)
    if e.code == "retry_limit":
        return t(DEFAULT_LANG, "toast_retry_limit")
    if e.code == "not_retryable":
        return t(DEFAULT_LANG, "cmd_not_retryable", id=vid)
    if e.code in ("invalid_tags", "empty_patch"):
        return t(DEFAULT_LANG, "cmd_invalid_tags")
    if e.code == "invalid_request":
        return t(DEFAULT_LANG, "cmd_bad_query")
    if e.status == 429 or e.code == "rate_limited":
        return t(DEFAULT_LANG, "cmd_rate_limited", seconds=e.retry_after or 60)
    if e.status == 0 or e.status >= 500 or e.code in UNAVAILABLE:
        return t(DEFAULT_LANG, "err_retry")
    return t(DEFAULT_LANG, "err_internal")


async def guard(message: Message, coro, vid: int = 0) -> None:
    """Run a command's work and answer its failure in a new message."""
    try:
        await coro
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "command failed: status=%s code=%s", e.status, e.code)
        await message.answer(error_text(e, vid), reply_markup=video_kb(vid) if e.code == "not_retryable" else None)
    except Exception as e:
        log.error("command crashed: %s", type(e).__name__)
        await message.answer(t(DEFAULT_LANG, "err_internal"))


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
    await edit(bot, chat, msg, card_text(DEFAULT_LANG, v), card_kb(v, back=back))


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
        await try_edit(bot, chat, msg, card_text(DEFAULT_LANG, v), card_kb(v, back=back))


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


async def _named_video(api: ApiClient, tg: int, q: str) -> dict | None:
    """Return the video a query names by its number alone, or None."""
    m = re.fullmatch(r"#?([0-9]{1,9})", q.strip())
    if not m:
        return None
    try:
        return await api.get_video(tg, int(m[1]))
    except BotApiError as e:
        if e.code != "not_found":
            raise
        return None


async def show_results(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, q: str | None, offset: int = 0,
                       hint: str | None = None, errors: bool = False) -> None:
    async def fetch(at: int) -> dict:
        if q:
            return await api.search(tg, q, PAGE, at)
        return await api.list_videos(tg, PAGE, at, **({"status": "error"} if errors else {}))

    named = await _named_video(api, tg, q) if q else None
    data = await fetch(offset)
    if not data["items"] and offset > 0:
        offset = 0
        data = await fetch(0)
    # With nothing else to choose from, the named video is the answer itself.
    if named and data["total"] <= 1 and all(v["id"] == named["id"] for v in data["items"]):
        # An older results message may show this card, which has nowhere to return to even after a redraw.
        await forget_results(state, chat, msg)
        await edit(bot, chat, msg, card_text(DEFAULT_LANG, named), card_kb(named))
        return
    await state.update_data(search={"q": q, "offset": offset, "errors": errors})
    await remember_results(state, chat, msg)
    if not data["items"]:
        if q:
            await edit(bot, chat, msg, t(DEFAULT_LANG, "results_none"), None)
        elif errors:
            await edit(bot, chat, msg, t(DEFAULT_LANG, "results_no_errors"), _kb(_filter_row(True)))
        else:
            await edit(bot, chat, msg, t(DEFAULT_LANG, "results_empty_archive"), None)
        return
    text = results_text(data["items"], offset, data["total"], q, errors)
    kb = results_kb(data["items"], offset, data["total"], None if q else errors, named["id"] if named else None)
    await edit(bot, chat, msg, f"{hint}\n{text}" if hint else text, kb)
