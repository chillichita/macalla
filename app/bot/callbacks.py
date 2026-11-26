"""Button handlers and text-wait modes (note, tag, search) of step 1.5-E..G.
Screen state lives in aiogram FSM data (Redis): data["mode"] (the active wait), data["tags"] (names fixed when the tag screen
opened), data["search"] (query of the last result list)."""
import asyncio
import logging
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.bot import ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS, extract_links
from app.bot.messages import Raw, card_text, esc, t
from app.config import settings

log = logging.getLogger("macalla.bot")
router = Router()
LANG = ui.LANG
NOTE_MAX = 4000
_tasks: set[asyncio.Task] = set()  # strong refs to the timeout tasks


class Mode(StatesGroup):
    note = State()
    tag = State()
    search = State()


_KIND_STATE = {"note": Mode.note, "tag": Mode.tag, "search": Mode.search}
_TIMEOUT = {"note": "bot_note_timeout", "tag": "bot_tag_timeout", "search": "bot_search_timeout"}


# --- modes --------------------------------------------------------------------------------------


async def _mode(state: FSMContext) -> dict | None:
    return (await state.get_data()).get("mode")


async def end_mode(state: FSMContext) -> None:
    await state.set_state(None)  # keeps data: the search and tag screens stay usable
    await state.update_data(mode=None)


async def start_mode(bot, state: FSMContext, kind: str, vid: int, chat: int, msg: int, ref: tuple[int, int] | None = None) -> None:
    """One active mode per user: a new one replaces the old. chat/msg = the prompt, ref = the screen to refresh afterwards."""
    seconds = getattr(settings, _TIMEOUT[kind])
    token = time.time_ns()
    await state.set_state(_KIND_STATE[kind])
    await state.update_data(mode={"kind": kind, "vid": vid, "chat": chat, "msg": msg, "ref": list(ref) if ref else None,
                                  "token": token, "deadline": time.time() + seconds})
    task = asyncio.create_task(_expire(bot, state, token, seconds))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _close_prompt(bot, m: dict, key: str, **kw) -> None:
    if m["kind"] != "search":  # the search prompt is the Find screen itself: it stays as is
        await ui.edit(bot, m["chat"], m["msg"], t(LANG, key, **kw), None)


async def _expire(bot, state: FSMContext, token: int, seconds: float) -> None:
    try:
        await asyncio.sleep(seconds)
        m = await _mode(state)
        if m and m["token"] == token:
            await end_mode(state)
            await _close_prompt(bot, m, f"{m['kind']}_timeout")
    except Exception as e:  # a timeout task must never crash the loop
        log.warning("mode timeout failed: %s", type(e).__name__)


# --- shared pieces ------------------------------------------------------------------------------


def _tags(v: dict) -> list[str]:
    return list(dict.fromkeys((v.get("ai_tags") or []) + (v.get("user_tags") or [])))


async def show_card(bot, chat: int, msg: int, v: dict, *, expanded=False, back=False) -> None:
    await ui.edit(bot, chat, msg, card_text(LANG, v), ui.card_kb(v, expanded=expanded, back=back))


async def show_results(bot, api: ApiClient, state: FSMContext, tg: int, chat: int, msg: int, q: str | None, offset: int = 0) -> None:
    data = await (api.search(tg, q, ui.PAGE, offset) if q else api.list_videos(tg, ui.PAGE, offset))
    if not data["items"] and offset > 0:  # the last page emptied (deletions): go to the first one
        offset = 0
        data = await (api.search(tg, q, ui.PAGE, 0) if q else api.list_videos(tg, ui.PAGE, 0))
    await state.update_data(search={"q": q, "offset": offset})
    if not data["items"]:
        text = t(LANG, "results_none" if q else "results_empty_archive")
        kb = ui.back_kb() if q is None else ui.home_kb()
        await ui.edit(bot, chat, msg, text, kb)
        return
    await ui.edit(bot, chat, msg, ui.results_text(data["items"], offset, data["total"], q),
                  ui.results_kb(data["items"], offset, data["total"]))


async def open_results(message: Message, api: ApiClient, state: FSMContext, bot, q: str | None) -> None:
    """/search word and /archive: a new message that becomes the result list."""
    await end_mode(state)
    sent = await message.answer(t(LANG, "searching"))
    await show_results(bot, api, state, message.from_user.id, sent.chat.id, sent.message_id, q)


async def open_find(message: Message, state: FSMContext, bot) -> None:
    sent = await message.answer(ui.find_text(), reply_markup=ui.find_kb())
    await start_mode(bot, state, "search", 0, sent.chat.id, sent.message_id)


async def total_records(api: ApiClient, tg: int) -> int:
    return (await api.list_videos(tg, 1)).get("total", 0)


# --- callbacks ----------------------------------------------------------------------------------


class Ctx:
    def __init__(self, cq: CallbackQuery, cb: ui.Cb, api: ApiClient, bot, state: FSMContext, store):
        self.cq, self.cb, self.api, self.bot, self.state, self.store = cq, cb, api, bot, state, store
        self.tg = cq.from_user.id
        self.chat, self.msg = cq.message.chat.id, cq.message.message_id
        self.answered = False

    async def ack(self, text: str | None = None) -> None:
        if not self.answered:
            self.answered = True
            try:
                await self.cq.answer(text)
            except TelegramBadRequest:  # the query is too old (slow API): the edit already told the user
                pass

    def has_back(self) -> bool:
        rows = getattr(getattr(self.cq.message, "reply_markup", None), "inline_keyboard", None) or []
        return any(getattr(b, "callback_data", "") and ":bk" in (b.callback_data or "") for r in rows for b in r)

    async def video(self) -> dict | None:
        """Every button re-reads the record; a record that is gone turns the message into 'deleted' and gives a toast."""
        try:
            return await self.api.get_video(self.tg, self.cb.v)
        except BotApiError as e:
            if e.code != "not_found":
                raise
            await self.ack(t(LANG, "toast_gone"))
            await ui.edit(self.bot, self.chat, self.msg, t(LANG, "gone", id=self.cb.v), None)
            return None


async def a_more(c: Ctx, expanded: bool) -> None:
    v = await c.video()
    if v:
        await ui.edit_markup(c.bot, c.chat, c.msg, ui.card_kb(v, expanded=expanded, back=c.has_back()))


async def a_tags(c: Ctx) -> None:
    v = await c.video()
    if not v:
        return
    names = _tags(v)
    await c.state.update_data(tags={"vid": v["id"], "names": names})
    await ui.edit(c.bot, c.chat, c.msg, ui.tags_text(v["id"], names), ui.tags_kb(v["id"], names, set(names)))


async def a_toggle(c: Ctx) -> None:
    data = (await c.state.get_data()).get("tags")
    if not data or data["vid"] != c.cb.v or c.cb.i >= len(data["names"]):
        await a_tags(c)  # state lost (restart, old message): rebuild the screen
        return
    v = await c.video()
    if not v:
        return
    name, active = data["names"][c.cb.i], set(_tags(v))
    try:
        v2 = await (c.api.patch_tags(c.tg, v["id"], [], [name]) if name in active else c.api.patch_tags(c.tg, v["id"], [name], []))
    except BotApiError as e:
        if e.code != "invalid_tags":
            raise
        await c.ack(t(LANG, "toast_tag_limit"))
        return
    await c.ack(t(LANG, "toast_tag_removed" if name in active else "toast_tag_restored", tag=name))
    await ui.edit(c.bot, c.chat, c.msg, ui.tags_text(v["id"], data["names"]), ui.tags_kb(v["id"], data["names"], set(_tags(v2))))


async def a_tags_done(c: Ctx) -> None:
    await c.state.update_data(tags=None)
    m = await _mode(c.state)
    if m and m["kind"] == "tag" and m["vid"] == c.cb.v:  # leaving the screen drops its pending prompt
        await end_mode(c.state)
        await _close_prompt(c.bot, m, "tag_cancel")
    v = await c.video()
    if v:
        await show_card(c.bot, c.chat, c.msg, v)


async def a_prompt(c: Ctx, kind: str) -> None:
    v = await c.video()
    if not v:
        return
    key = "note_ask" if kind == "note" else "tag_ask"
    seconds = getattr(settings, _TIMEOUT[kind])
    sent = await c.cq.message.answer(t(LANG, key, id=v["id"], s=seconds), reply_markup=ui.cancel_kb(v["id"], kind == "tag"))
    await start_mode(c.bot, c.state, kind, v["id"], sent.chat.id, sent.message_id, ref=(c.chat, c.msg))


async def a_cancel(c: Ctx) -> None:
    kind = "tag" if c.cb.i else "note"
    m = await _mode(c.state)
    if m and m["kind"] == kind and m["msg"] == c.msg:
        await end_mode(c.state)
    await ui.edit(c.bot, c.chat, c.msg, t(LANG, f"{kind}_cancel"), None)  # also for a prompt whose mode is long gone


async def a_delete_preview(c: Ctx) -> None:
    v = await c.video()
    if v:
        await ui.edit(c.bot, c.chat, c.msg, ui.delete_text(v), ui.delete_kb(v["id"]))


async def a_delete_cancel(c: Ctx) -> None:
    v = await c.video()
    if v:
        await c.ack(t(LANG, "toast_delete_cancel"))
        await show_card(c.bot, c.chat, c.msg, v, back=c.has_back())


async def a_delete(c: Ctx) -> None:
    try:
        await c.api.delete_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code != "not_found":  # already gone is the goal
            raise
    await c.ack(t(LANG, "toast_deleted", id=c.cb.v))
    await ui.edit(c.bot, c.chat, c.msg, t(LANG, "gone", id=c.cb.v), None)


async def a_retry(c: Ctx) -> None:
    try:
        await c.api.retry_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code == "not_found":
            await c.video()  # turns the message into 'deleted'
            return
        if e.code in ("retry_limit", "not_retryable"):
            await c.ack(t(LANG, "toast_retry_limit"))
            v = await c.video()
            if v:
                await ui.edit_markup(c.bot, c.chat, c.msg, ui.card_kb(v))
            return
        raise
    await c.ack(t(LANG, "toast_retried"))
    if await ui.edit(c.bot, c.chat, c.msg, t(LANG, "accepted", id=c.cb.v), None) and c.store is not None:
        await c.store.set_msg(c.cb.v, c.chat, c.msg)  # the new card replaces this message


async def a_home(c: Ctx) -> None:
    await end_mode(c.state)
    await ui.edit(c.bot, c.chat, c.msg, ui.home_text(await total_records(c.api, c.tg)), ui.home_kb())


async def a_how(c: Ctx) -> None:
    await ui.edit(c.bot, c.chat, c.msg, ui.how_text(MAX_LINKS), ui.back_kb())


async def a_find(c: Ctx) -> None:
    await ui.edit(c.bot, c.chat, c.msg, ui.find_text(), ui.find_kb())
    await start_mode(c.bot, c.state, "search", 0, c.chat, c.msg)


async def a_page(c: Ctx) -> None:
    q = ((await c.state.get_data()).get("search") or {}).get("q")
    await show_results(c.bot, c.api, c.state, c.tg, c.chat, c.msg, q, c.cb.i)


async def a_open(c: Ctx) -> None:
    v = await c.video()
    if v:
        await show_card(c.bot, c.chat, c.msg, v, back=True)


async def a_back(c: Ctx) -> None:
    s = (await c.state.get_data()).get("search") or {}
    await show_results(c.bot, c.api, c.state, c.tg, c.chat, c.msg, s.get("q"), s.get("offset", 0))


_ACTIONS = {
    "mo": lambda c: a_more(c, True), "ls": lambda c: a_more(c, False), "tg": a_tags, "tt": a_toggle, "td": a_tags_done,
    "ta": lambda c: a_prompt(c, "tag"), "nt": lambda c: a_prompt(c, "note"), "cx": a_cancel,
    "dl": a_delete_preview, "dn": a_delete_cancel, "dy": a_delete, "rt": a_retry,
    "hm": a_home, "hp": a_how, "fd": a_find, "pg": a_page, "op": a_open, "bk": a_back,
}


@router.callback_query(ui.Cb.filter())
async def on_callback(cq: CallbackQuery, callback_data: ui.Cb, api: ApiClient, bot, state: FSMContext, store=None) -> None:
    if cq.message is None:  # inline or too old to edit: nothing to act on
        await cq.answer()
        return
    c = Ctx(cq, callback_data, api, bot, state, store)
    handler = _ACTIONS.get(callback_data.a)
    try:
        if handler:
            await handler(c)
        await c.ack()  # after the work: a toast needs its result, and a failure can still become the error toast
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "callback failed: status=%s code=%s", e.status, e.code)
        await c.ack(t(LANG, "toast_error"))
    except Exception as e:  # a bug must not leave the spinner on the button
        log.error("callback crashed: %s", type(e).__name__)
        await c.ack(t(LANG, "toast_error"))


# --- text in a mode -----------------------------------------------------------------------------


@router.message(StateFilter(Mode.note, Mode.tag, Mode.search), F.text.startswith("/"))
async def on_command_in_mode(message: Message, bot, state: FSMContext) -> None:
    """Any command cancels the mode, then runs as usual."""
    m = await _mode(state)
    await end_mode(state)
    if m:
        await _close_prompt(bot, m, f"{m['kind']}_cancel")
    raise SkipHandler


@router.message(StateFilter(Mode.note, Mode.tag, Mode.search), F.text)
async def on_mode_text(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    m = await _mode(state)
    if not m:  # state without data (Redis was cleared): behave as no mode
        await state.set_state(None)
        raise SkipHandler
    kind, tg = m["kind"], message.from_user.id
    if time.time() > m["deadline"]:  # the timeout task died with a restart
        await end_mode(state)
        await _close_prompt(bot, m, f"{kind}_timeout")
        raise SkipHandler
    text = message.text or ""
    if extract_links(text, message.entities) and not re.sub(r"https?://\S+", "", text).strip():
        await end_mode(state)
        await _close_prompt(bot, m, f"{kind}_link")
        raise SkipHandler  # on_text takes the links as new videos
    if kind == "search":
        await open_results(message, api, state, bot, text.strip()[:200])
        return
    vid = m["vid"]
    try:
        if kind == "note":
            if len(text) > NOTE_MAX:
                await message.answer(t(LANG, "cmd_note_too_long"))
                return
            v = await api.patch_note(tg, vid, text.strip() or None)
        else:
            names = [x.strip() for x in text.split(",") if x.strip()]
            v = await api.patch_tags(tg, vid, names, [])
    except BotApiError as e:
        if e.code == "not_found":
            await end_mode(state)
            await _close_prompt(bot, m, "mode_gone", id=vid)
            return
        if e.code in ("invalid_tags", "empty_patch"):
            await message.answer(t(LANG, "cmd_invalid_tags"))
            return  # still waiting: the user can try again
        log.warning("mode save failed: status=%s code=%s", e.status, e.code)
        await message.answer(t(LANG, "err_unavailable" if e.status >= 500 or e.status == 0 else "err_internal"))
        return
    await end_mode(state)
    await _close_prompt(bot, m, f"{kind}_got", id=vid)
    if kind == "note":
        await message.answer(t(LANG, "note_saved", id=vid))
        if m.get("ref"):
            await show_card(bot, m["ref"][0], m["ref"][1], v)
    else:
        await message.answer(t(LANG, "tags_added", id=vid, tags=Raw(", ".join(esc(x) for x in names))))
        screen = (await state.get_data()).get("tags")
        if m.get("ref") and screen and screen["vid"] == vid:
            merged = list(dict.fromkeys(screen["names"] + _tags(v)))
            await state.update_data(tags={"vid": vid, "names": merged})
            await ui.edit(bot, m["ref"][0], m["ref"][1], ui.tags_text(vid, merged), ui.tags_kb(vid, merged, set(_tags(v))))
