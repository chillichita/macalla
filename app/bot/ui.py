"""Bot screens: callback data, keyboards, screen texts and the single place that edits messages (step 1.5-D/E)."""
import asyncio
import time

from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton as Btn
from aiogram.types import InlineKeyboardMarkup

from app.bot.messages import Raw, esc, plural, t
from app.config import settings

LANG = "ru"
RETRY_MAX = 3  # mirrors app.api.routes.MAX_RETRIES (the bot does not import the API package)
NO_RETRY = ("too_long", "too_large")  # the same video hits the same limit again
PAGE = 5
MAX_TAG_BUTTONS = 30


class Cb(CallbackData, prefix="m"):
    """a = action, v = video id, i = tag index or result offset. Tag names never go into callback_data (64 bytes)."""

    a: str
    v: int = 0
    i: int = 0


def _b(key: str, **cb) -> Btn:
    return Btn(text=t(LANG, key), callback_data=Cb(**cb).pack())


def _short(text: str, n: int = 18) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


# --- keyboards ----------------------------------------------------------------------------------


def card_kb(v: dict, *, expanded: bool = False, back: bool = False) -> InlineKeyboardMarkup:
    vid, rows = v["id"], []
    if v.get("status") == "done":
        row = [_b("btn_tags", a="tg", v=vid), _b("btn_note", a="nt", v=vid)]
        if v.get("url"):
            row.append(Btn(text=t(LANG, "btn_tiktok"), url=v["url"]))
        row.append(_b("btn_less", a="ls", v=vid) if expanded else _b("btn_more", a="mo", v=vid))
        rows.append(row)
        if expanded:
            rows.append([_b("btn_delete", a="dl", v=vid)])
    elif v.get("status") == "error":
        retry = (v.get("retry_count") or 0) < RETRY_MAX and v.get("error_reason") not in NO_RETRY
        row = [_b("btn_retry", a="rt", v=vid)] if retry else []
        rows.append(row + [_b("btn_delete", a="dl", v=vid)])
    if back:
        rows.append([_b("btn_to_results", a="bk")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tags_kb(vid: int, names: list[str], active: set[str]) -> InlineKeyboardMarkup:
    btns = [
        Btn(text=("✅ " if n in active else "⬜ ") + _short(n), callback_data=Cb(a="tt", v=vid, i=i).pack())
        for i, n in enumerate(names[:MAX_TAG_BUTTONS])
    ]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    rows.append([_b("btn_add_tag", a="ta", v=vid), _b("btn_done", a="td", v=vid)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_kb(vid: int, tag: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_cancel", a="cx", v=vid, i=int(tag))]])


def delete_kb(vid: int) -> InlineKeyboardMarkup:
    danger = Btn(text=t(LANG, "btn_delete"), callback_data=Cb(a="dy", v=vid).pack(), style="danger")
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_cancel", a="dn", v=vid), danger]])


def home_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_find", a="fd"), _b("btn_how", a="hp")]])


def back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_back", a="hm")]])


def find_kb() -> InlineKeyboardMarkup:
    return back_kb()


def results_kb(items: list[dict], offset: int, total: int) -> InlineKeyboardMarkup:
    rows = [[Btn(text=f"#{v['id']}", callback_data=Cb(a="op", v=v["id"]).pack()) for v in items]]
    nav = []
    if offset > 0:
        nav.append(_b("btn_prev", a="pg", i=max(offset - PAGE, 0)))
    if offset + PAGE < total:
        nav.append(_b("btn_next", a="pg", i=offset + PAGE))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def retry_kb(vid: int) -> InlineKeyboardMarkup:
    return card_kb({"id": vid, "status": "error"})


# --- texts --------------------------------------------------------------------------------------


def home_text(total: int) -> str:
    meta = t(LANG, "home_meta", n=total, word=plural(total, t(LANG, "plural_record"))) if total else t(LANG, "home_meta_empty")
    return "\n".join([t(LANG, "home_title"), t(LANG, "home_body"), meta])


def how_text(max_links: int) -> str:
    return "\n".join([t(LANG, "how_title"), t(LANG, "how_body"), t(LANG, "how_meta", max=max_links)])


def find_text() -> str:
    return t(LANG, "find_prompt") + "\n" + t(LANG, "find_meta")


def _one_line(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def results_text(items: list[dict], offset: int, total: int, q: str | None) -> str:
    head = t(LANG, "results_head_q", q=_one_line(q, 60), total=total) if q else t(LANG, "results_head_all", total=total)
    lines = [f"<b>{head}</b>"]
    for v in items:
        icon = "" if v.get("status") == "done" else "⏳ " if v.get("status") != "error" else "✕ "
        title = esc(_one_line(v.get("title") or "без названия", 70))
        lines.append(f"\n<b>#{v['id']}</b> {icon}{title}")
        if v.get("ai_summary"):
            lines.append(f"<i>{esc(_one_line(v['ai_summary'], 90))}</i>")
    lines.append("\n" + t(LANG, "results_shown", a=offset + 1, b=offset + len(items), total=total))
    return "\n".join(lines)


def tags_text(vid: int, names: list[str]) -> str:
    return t(LANG, "tags_screen" if names else "tags_screen_empty", id=vid)


def delete_text(v: dict) -> str:
    preview = _one_line(v.get("ai_summary") or v.get("title") or "", 90)
    n = len(v.get("ai_tags") or []) + len(v.get("user_tags") or [])
    return t(LANG, "delete_preview", id=v["id"], preview=preview, tags=n,
             note=Raw(t(LANG, "note_yes" if v.get("user_note") else "note_no")))


def progress_bar(k: int, n: int, width: int = 7) -> str:
    full = round(width * k / n) if n else 0
    return "▓" * full + "░" * (width - full)


# --- editing ------------------------------------------------------------------------------------

_last_edit: dict[tuple[int, int], float] = {}


async def edit(bot, chat_id: int, message_id: int, text: str, markup=None, *, sleep=asyncio.sleep, clock=time.monotonic) -> bool:
    """Edits one message at most once per bot_edit_interval; 'not modified' counts as success. False = the message is gone."""
    key = (chat_id, message_id)
    now = clock()
    slot = max(now, _last_edit.get(key, float("-inf")) + settings.bot_edit_interval)
    if len(_last_edit) > 2000:
        _last_edit.clear()
    _last_edit[key] = slot  # reserved before the sleep: a concurrent edit takes the next slot
    if slot > now:
        await sleep(slot - now)
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML", reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" in str(e):
            return True
        return False  # message deleted, too old, or unparsable: callers fall back to a new message
    return True


async def edit_markup(bot, chat_id: int, message_id: int, markup) -> None:
    try:
        await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=markup)
    except TelegramBadRequest:
        pass  # not modified or message gone: nothing to show
