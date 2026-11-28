import asyncio
import time

from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardButton as Btn
from aiogram.types import InlineKeyboardMarkup

from app.bot.api_client import ApiClient
from app.bot.messages import DEFAULT_LANG, Raw, card_text, cut, esc, plural, t
from app.config import settings
from app.shared.schemas import MAX_RETRIES

# Retrying these would hit the same limit again.
NO_RETRY = ("too_long", "too_large")
PAGE = 5
MAX_TAG_BUTTONS = 30


# Telegram limits callback_data to 64 bytes: a is the action, v a video id, i a tag index or result offset.
class Cb(CallbackData, prefix="m"):

    a: str
    v: int = 0
    i: int = 0


def _b(key: str, **cb) -> Btn:
    return Btn(text=t(DEFAULT_LANG, key), callback_data=Cb(**cb).pack())


def card_kb(v: dict, *, expanded: bool = False, back: bool = False) -> InlineKeyboardMarkup:
    vid, rows = v["id"], []
    if v.get("status") == "done":
        row = [_b("btn_tags", a="tg", v=vid), _b("btn_note", a="nt", v=vid)]
        if v.get("url"):
            row.append(Btn(text=t(DEFAULT_LANG, "btn_tiktok"), url=v["url"]))
        row.append(_b("btn_less", a="ls", v=vid) if expanded else _b("btn_more", a="mo", v=vid))
        rows.append(row)
        if expanded:
            rows.append([_b("btn_delete", a="dl", v=vid)])
    elif v.get("status") == "error":
        retry = (v.get("retry_count") or 0) < MAX_RETRIES and v.get("error_reason") not in NO_RETRY
        row = [_b("btn_retry", a="rt", v=vid)] if retry else []
        rows.append(row + [_b("btn_delete", a="dl", v=vid)])
    if back:
        rows.append([_b("btn_to_results", a="bk")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tags_kb(vid: int, names: list[str], active: set[str]) -> InlineKeyboardMarkup:
    btns = [
        Btn(text=("✅ " if n in active else "⬜ ") + cut(n, 18, rstrip=False), callback_data=Cb(a="tt", v=vid, i=i).pack())
        for i, n in enumerate(names[:MAX_TAG_BUTTONS])
    ]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    rows.append([_b("btn_add_tag", a="ta", v=vid), _b("btn_done", a="td", v=vid)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_kb(vid: int, tag: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_cancel", a="cx", v=vid, i=int(tag))]])


def delete_kb(vid: int) -> InlineKeyboardMarkup:
    danger = Btn(text=t(DEFAULT_LANG, "btn_delete"), callback_data=Cb(a="dy", v=vid).pack(), style="danger")
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_cancel", a="dn", v=vid), danger]])


def home_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_find", a="fd"), _b("btn_how", a="hp")]])


def back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_b("btn_back", a="hm")]])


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


def home_text(total: int) -> str:
    meta = t(DEFAULT_LANG, "home_meta", n=total, word=plural(total, t(DEFAULT_LANG, "plural_record"))) if total else t(DEFAULT_LANG, "home_meta_empty")
    return "\n".join([t(DEFAULT_LANG, "home_title"), t(DEFAULT_LANG, "home_body"), meta])


def how_text(max_links: int) -> str:
    return "\n".join([t(DEFAULT_LANG, "how_title"), t(DEFAULT_LANG, "how_body"), t(DEFAULT_LANG, "how_meta", max=max_links)])


def find_text() -> str:
    return t(DEFAULT_LANG, "find_prompt") + "\n" + t(DEFAULT_LANG, "find_meta")


def results_text(items: list[dict], offset: int, total: int, q: str | None) -> str:
    head = t(DEFAULT_LANG, "results_head_q", q=cut(q, 60, collapse=True), total=total) if q else t(DEFAULT_LANG, "results_head_all", total=total)
    lines = [f"<b>{head}</b>"]
    for v in items:
        icon = "" if v.get("status") == "done" else "⏳ " if v.get("status") != "error" else "✕ "
        title = esc(cut(v.get("title") or t(DEFAULT_LANG, "untitled"), 70, collapse=True))
        lines.append(f"\n<b>#{v['id']}</b> {icon}{title}")
        if v.get("ai_summary"):
            lines.append(f"<i>{esc(cut(v['ai_summary'], 90, collapse=True))}</i>")
    lines.append("\n" + t(DEFAULT_LANG, "results_shown", a=offset + 1, b=offset + len(items), total=total))
    return "\n".join(lines)


def tag_names(v: dict) -> list[str]:
    return list(dict.fromkeys((v.get("ai_tags") or []) + (v.get("user_tags") or [])))


def tags_text(vid: int, names: list[str]) -> str:
    return t(DEFAULT_LANG, "tags_screen" if names else "tags_screen_empty", id=vid)


def delete_text(v: dict) -> str:
    preview = cut(v.get("ai_summary") or v.get("title") or "", 90, collapse=True)
    n = len(v.get("ai_tags") or []) + len(v.get("user_tags") or [])
    return t(DEFAULT_LANG, "delete_preview", id=v["id"], preview=preview, tags=n,
             note=Raw(t(DEFAULT_LANG, "note_yes" if v.get("user_note") else "note_no")))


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
    except TelegramBadRequest:
        # The message is not modified or gone, so there is nothing to show.
        pass


async def show_card(bot, chat: int, msg: int, v: dict, *, expanded=False, back=False) -> None:
    await edit(bot, chat, msg, card_text(DEFAULT_LANG, v), card_kb(v, expanded=expanded, back=back))


async def show_results(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, q: str | None, offset: int = 0) -> None:
    data = await (api.search(tg, q, PAGE, offset) if q else api.list_videos(tg, PAGE, offset))
    if not data["items"] and offset > 0:
        offset = 0
        data = await (api.search(tg, q, PAGE, 0) if q else api.list_videos(tg, PAGE, 0))
    await state.update_data(search={"q": q, "offset": offset})
    if not data["items"]:
        text = t(DEFAULT_LANG, "results_none" if q else "results_empty_archive")
        kb = back_kb() if q is None else home_kb()
        await edit(bot, chat, msg, text, kb)
        return
    await edit(bot, chat, msg, results_text(data["items"], offset, data["total"], q),
               results_kb(data["items"], offset, data["total"]))
