"""Lists shown in one message each: the archive and its filters, a search, the tags and the videos of a tag."""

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
    display_title,
    esc,
    hashtag,
    short_reason,
    t,
)
from app.shared.schemas import PROCESSING_STATUSES
from app.shared.search import search_query
from app.shared.summary import without_label

PAGE = 5
TAG_PAGE = 10
# The position is the "i" of the filter button; the first two are what buttons already in chats carry.
FILTERS = ("all", "errors", "processing")
FILTER_ROW = (0, 2, 1)
# The "v" of a paging button names the list: a search or the archive, errors, the videos of a tag, processing.
PAGE_OF_TAG = 2
PAGE_OF_FILTER = (0, 1, 3)
# A tag button is alone in its row, so it may be longer than the other labels.
TAG_LABEL_MAX = 40
FOUND_FIELDS = ("title", "author", "tag", "summary", "note", "transcript")
# The API cuts its snippets to this length, but not an author, whose long name could overflow the message.
FOUND_MAX = 80


def _filter_row(selected: int) -> list:
    labels = [t(DEFAULT_LANG, f"btn_filter_{FILTERS[i]}") for i in FILTER_ROW]
    return [ui.button(t(DEFAULT_LANG, "btn_selected", label=Raw(x)) if i == selected else x, a="fl", i=i)
            for i, x in zip(FILTER_ROW, labels)]


def _tag_button(i: int, tag: dict):
    room = TAG_LABEL_MAX - len(t(DEFAULT_LANG, "label_only_tag", tag="", n=tag["count"]))
    name = Raw(cut(tag["name"], room, rstrip=False))
    return ui.button(t(DEFAULT_LANG, "label_only_tag", tag=name, n=tag["count"]), a="st", i=i)


def _ask_row() -> list:
    return [ui.text_button("btn_ask", a="ak")]


def _askable(q: str | None) -> bool:
    """Tell whether a search can be asked as a question: a tag or a video number is not one."""
    return bool(q) and not q.startswith("#") and not re.fullmatch(r"[0-9]{1,9}", q.strip())


def _paging(action: str, offset: int, total: int, page: int, v: int = 0) -> list:
    nav = []
    if offset > 0:
        nav.append(ui.text_button("btn_prev", a=action, v=v, i=max(offset - page, 0)))
    if offset + page < total:
        nav.append(ui.text_button("btn_next", a=action, v=v, i=offset + page))
    return nav


def results_kb(items: list[dict], offset: int, total: int, selected: int | None, open_id: int | None = None,
               tags: list[dict] | None = None, back: tuple[str, str] | None = None,
               ask: bool = False) -> InlineKeyboardMarkup:
    """selected is the archive filter, None for a search and a tag list; back, as (text key, action), marks a tag list.

    open_id is the video a number query names.
    """
    if selected is not None:
        top = _filter_row(selected)
    elif open_id is not None:
        top = [ui.button(t(DEFAULT_LANG, "btn_open_video", id=open_id), a="op", v=open_id)]
    else:
        top = []
    numbers = [ui.button(f"#{v['id']}", a="op", v=v["id"]) for v in items]
    flag = PAGE_OF_TAG if back else PAGE_OF_FILTER[selected or 0]
    nav = _paging("pg", offset, total, PAGE, flag)
    below = [ui.text_button(back[0], a=back[1])] if back else []
    tag_rows = [[_tag_button(i, x)] for i, x in enumerate(tags or [])]
    return ui.keyboard(top, numbers, nav, *tag_rows, below, _ask_row() if ask else [])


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
        status, title = v.get("status"), display_title(DEFAULT_LANG, v)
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
            lines.append(f"<i>{esc(cut(without_label(v['ai_summary']), 90, collapse=True))}</i>")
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


def _tag_count_button(offset: int, i: int, tag: dict):
    count = t(DEFAULT_LANG, "label_tag_count", tag="", n=tag["count"])
    # Only the name is cut, so that the number stays in sight.
    name = Raw(cut(hashtag(tag["name"]), ui.LABEL_MAX - len(count), rstrip=False))
    return ui.button(t(DEFAULT_LANG, "label_tag_count", tag=name, n=tag["count"]), a="to", v=offset, i=i)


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
                       hint: str | None = None, errors: bool = False, processing: bool = False) -> None:
    selected = 1 if errors else 2 if processing else 0
    status = "error" if errors else list(PROCESSING_STATUSES) if processing else None

    async def fetch(at: int) -> dict:
        if q:
            return await api.search(tg, search_query(q), PAGE, at)
        return await api.list_videos(tg, PAGE, at, **({"status": status} if status else {}))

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
    search = {"q": q, "offset": offset, "errors": errors, **({"processing": True} if processing else {})}
    tags = (data.get("tags") or []) if q else []
    await state.update_data(search=search)
    await _remember_list(state, chat, msg, {**search, "names": [x["name"] for x in tags]})
    await ui.remember_results(state, chat, msg)
    if not items:
        if empty_archive or not (q or selected):
            await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_empty_archive"), None)
        elif q:
            kb = ui.keyboard(_ask_row()) if _askable(q) else None
            await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_none"), kb)
        else:
            key = "results_no_errors" if errors else "results_idle"
            await ui.edit(bot, chat, msg, t(DEFAULT_LANG, key), ui.keyboard(_filter_row(selected)))
        return
    if q:
        head = t(DEFAULT_LANG, "results_head_q", q=cut(q, 60, collapse=True), total=total)
    else:
        head = t(DEFAULT_LANG, f"results_head_{FILTERS[selected]}", total=total)
    notes = tuple(t(DEFAULT_LANG, f"search_{x}") for x in ("truncated", "partial") if q and data.get(x))
    text = results_text(items, offset, total, head, search=bool(q), notes=notes)
    kb = results_kb(items, offset, total, None if q else selected, named["id"] if named else None, tags,
                    ask=_askable(q))
    await ui.edit(bot, chat, msg, f"{hint}\n{text}" if hint else text, kb)


async def show_tag(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, view: dict, tag: str,
                   offset: int = 0) -> None:
    """Show the videos of one tag in place of a search or of the tag screen; view says which, to lead back there."""
    data, offset = await _page(lambda at: api.list_videos(tg, PAGE, at, tag=tag), offset)
    search = {"q": view.get("q"), "offset": view.get("offset", 0), "errors": False, "tag": tag, "tag_offset": offset}
    # "tags_at" is the page of the tag screen the list was opened from.
    if "tags_at" in view:
        search["tags_at"] = view["tags_at"]
    back = ("btn_to_tags", "tb") if "tags_at" in view else ("btn_to_search", "sb")
    await state.update_data(search=search)
    await _remember_list(state, chat, msg, {**view, **search})
    await ui.remember_results(state, chat, msg)
    items, total, name = data["items"], data["total"], hashtag(tag)
    if not items:
        kb = ui.keyboard([ui.text_button(back[0], a=back[1])])
        await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "results_tag_empty", tag=name), kb)
        return
    text = results_text(items, offset, total, t(DEFAULT_LANG, "results_head_tag", tag=name, total=total))
    await ui.edit(bot, chat, msg, text, results_kb(items, offset, total, None, back=back))


async def show_tag_index(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, offset: int = 0) -> None:
    """Show a page of the user's tags with the number of videos of each."""
    data, offset = await _page(lambda at: api.list_tags(tg, TAG_PAGE, at), offset)
    items, total = data["items"], data["total"]
    # The message keeps the names, because a tag name does not fit into callback_data.
    await _remember_list(state, chat, msg, {"names": [x["name"] for x in items], "tags_at": offset})
    if not items:
        await ui.edit(bot, chat, msg, t(DEFAULT_LANG, "index_empty"), None)
        return
    shown = t(DEFAULT_LANG, "results_shown", a=offset + 1, b=offset + len(items), total=total)
    buttons = [_tag_count_button(offset, i, x) for i, x in enumerate(items)]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    kb = ui.keyboard(*rows, _paging("tl", offset, total, TAG_PAGE))
    await ui.edit(bot, chat, msg, f"{t(DEFAULT_LANG, 'index_head', total=total)}\n\n{shown}", kb)
