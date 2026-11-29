"""Result lists: the archive, the errors, a search and the videos of one tag, each shown in one message."""

import re

from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup

from app.bot import ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.messages import (
    DEFAULT_LANG,
    Raw,
    card_text,
    cut,
    esc,
    hashtag,
    short_reason,
    t,
)

PAGE = 5
# A tag button is alone in its row, so it may be longer than the other labels.
TAG_LABEL_MAX = 40
FOUND_FIELDS = ("title", "author", "tag", "summary", "note", "transcript")
# The API cuts its snippets to this length, but not an author, whose long name could overflow the message.
FOUND_MAX = 80


def _filter_row(errors: bool) -> list:
    labels = [t(DEFAULT_LANG, "btn_filter_all"), t(DEFAULT_LANG, "btn_filter_errors")]
    return [ui.button(t(DEFAULT_LANG, "btn_selected", label=Raw(x)) if i == errors else x, a="fl", i=i)
            for i, x in enumerate(labels)]


def _tag_button(i: int, tag: dict):
    room = TAG_LABEL_MAX - len(t(DEFAULT_LANG, "label_only_tag", tag="", n=tag["count"]))
    name = Raw(cut(tag["name"], room, rstrip=False))
    return ui.button(t(DEFAULT_LANG, "label_only_tag", tag=name, n=tag["count"]), a="st", i=i)


def results_kb(items: list[dict], offset: int, total: int, errors: bool | None, open_id: int | None = None,
               tags: list[dict] | None = None, of_tag: bool = False) -> InlineKeyboardMarkup:
    """errors is None for a search and a tag list, which have no archive filter; open_id is the video a number names."""
    if errors is not None:
        top = _filter_row(errors)
    elif open_id is not None:
        top = [ui.button(t(DEFAULT_LANG, "btn_open_video", id=open_id), a="op", v=open_id)]
    else:
        top = []
    numbers = [ui.button(f"#{v['id']}", a="op", v=v["id"]) for v in items]
    flag = 2 if of_tag else int(bool(errors))
    nav = []
    if offset > 0:
        nav.append(ui.text_button("btn_prev", a="pg", v=flag, i=max(offset - PAGE, 0)))
    if offset + PAGE < total:
        nav.append(ui.text_button("btn_next", a="pg", v=flag, i=offset + PAGE))
    back = [ui.text_button("btn_to_search", a="sb")] if of_tag else []
    return ui.keyboard(top, numbers, nav, *[[_tag_button(i, x)] for i, x in enumerate(tags or [])], back)


def _found_line(match: dict | None) -> str | None:
    if not match or match.get("field") not in FOUND_FIELDS:
        return None
    field, text = match["field"], cut(match.get("text") or "", FOUND_MAX, collapse=True)
    if field == "tag":
        text = hashtag(text)
    return t(DEFAULT_LANG, f"found_{field}", text=text)


def results_text(items: list[dict], offset: int, total: int, head: str, *, search: bool = False,
                 notes: tuple[str, ...] = ()) -> str:
    """A search shows where each video was found; the other lists show the start of the summary."""
    lines = [f"<b>{head}</b>", *notes]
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
        if search:
            if found := _found_line(v.get("match")):
                lines.append(f"<i>{found}</i>")
        elif v.get("ai_summary"):
            lines.append(f"<i>{esc(cut(v['ai_summary'], 90, collapse=True))}</i>")
    lines.append("\n" + t(DEFAULT_LANG, "results_shown", a=offset + 1, b=offset + len(items), total=total))
    return "\n".join(lines)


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


async def _page(fetch, offset: int) -> tuple[dict, int]:
    """Return a page and its offset, going back to the first one if this page has emptied."""
    data = await fetch(offset)
    if not data["items"] and offset > 0:
        return await fetch(0), 0
    return data, offset


def _key(chat: int, msg: int) -> str:
    return f"{chat}:{msg}"


async def list_view(state: FSMContext, chat: int, msg: int) -> dict | None:
    """Return the list this message shows: its query, page, filter, open tag and the names of its tag buttons."""
    return ((await state.get_data()).get("lists") or {}).get(_key(chat, msg))


async def _remember_list(state: FSMContext, chat: int, msg: int, view: dict) -> None:
    kept = {k: x for k, x in ((await state.get_data()).get("lists") or {}).items() if k != _key(chat, msg)}
    kept[_key(chat, msg)] = view
    await state.update_data(lists=dict(list(kept.items())[-ui.MAX_VIEWS:]))


async def show_results(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, q: str | None, offset: int = 0,
                       hint: str | None = None, errors: bool = False) -> None:
    async def fetch(at: int) -> dict:
        if q:
            return await api.search(tg, q, PAGE, at)
        return await api.list_videos(tg, PAGE, at, **({"status": "error"} if errors else {}))

    named = await _named_video(api, tg, q) if q else None
    data, offset = await _page(fetch, offset)
    # With nothing else to choose from, the named video is the answer itself.
    if named and data["total"] <= 1 and all(v["id"] == named["id"] for v in data["items"]):
        # An older results message may show this card, which has nowhere to return to even after a redraw.
        await ui.forget_results(state, chat, msg)
        await ui.edit(bot, chat, msg, card_text(DEFAULT_LANG, named), ui.card_kb(named))
        return
    items, total = data["items"], data["total"]
    # "Try another word" would mislead a user who has nothing saved yet.
    empty_archive = q and not items and not (await api.list_videos(tg, 1))["total"]
    search = {"q": q, "offset": offset, "errors": errors}
    tags = (data.get("tags") or []) if q else []
    await state.update_data(search=search)
    await _remember_list(state, chat, msg, {**search, "names": [x["name"] for x in tags]})
    await ui.remember_results(state, chat, msg)
    if not items:
        if empty_archive or not (q or errors):
            await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_empty_archive"), None)
        elif q:
            await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_none"), None)
        else:
            await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_no_errors"), ui.keyboard(_filter_row(True)))
        return
    if q:
        head = t(DEFAULT_LANG, "results_head_q", q=cut(q, 60, collapse=True), total=total)
    else:
        head = t(DEFAULT_LANG, "results_head_errors" if errors else "results_head_all", total=total)
    notes = tuple(t(DEFAULT_LANG, f"search_{x}") for x in ("truncated", "partial") if q and data.get(x))
    text = results_text(items, offset, total, head, search=bool(q), notes=notes)
    kb = results_kb(items, offset, total, None if q else errors, named["id"] if named else None, tags)
    await ui.edit(bot, chat, msg, f"{hint}\n{text}" if hint else text, kb)


async def show_tag(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, view: dict, tag: str,
                   offset: int = 0) -> None:
    """Show the videos of one tag in a message that had search results; view holds that search."""
    data, offset = await _page(lambda at: api.list_videos(tg, PAGE, at, tag=tag), offset)
    search = {"q": view["q"], "offset": view["offset"], "errors": False, "tag": tag, "tag_offset": offset}
    await state.update_data(search=search)
    await _remember_list(state, chat, msg, {**view, **search})
    await ui.remember_results(state, chat, msg)
    items, total, name = data["items"], data["total"], hashtag(tag)
    if not items:
        kb = ui.keyboard([ui.text_button("btn_to_search", a="sb")])
        await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_tag_empty", tag=name), kb)
        return
    text = results_text(items, offset, total, t(DEFAULT_LANG, "results_head_tag", tag=name, total=total))
    await ui.edit(bot, chat, msg, text, results_kb(items, offset, total, None, of_tag=True))
