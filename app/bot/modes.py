import asyncio
import logging
import math
import re
import time
import weakref

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from app.bot import ask, results, ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import extract_links
from app.bot.messages import DEFAULT_LANG, Raw, esc, plural, t
from app.config import settings
from app.shared.schemas import ASK_MAX, NOTE_MAX
from app.shared.tags import normalize_tags

log = logging.getLogger("macalla.bot")
router = Router()
# Keep strong references to the timeout tasks, because asyncio holds tasks only weakly.
_tasks: set[asyncio.Task] = set()
_locks: "weakref.WeakValueDictionary" = weakref.WeakValueDictionary()
# Telegram splits a long text into several messages; the parts after a refused one are dropped for this long.
SKIP_SECONDS = 5


# FSM data keys: "mode" is the active wait, "tags" the names fixed when a tag screen opened, "search" the last result
# list, "lists" the list each result message shows, "views" the messages showing a note screen or card,
# "skip_until" the end of the window for the parts of a long text.
class Mode(StatesGroup):
    note = State()
    tag = State()
    ask = State()


_KIND_STATE = {"note": Mode.note, "tag": Mode.tag, "ask": Mode.ask}
TIMEOUT = {"note": "bot_note_timeout", "tag": "bot_tag_timeout", "ask": "bot_ask_timeout"}


def user_lock(state: FSMContext, name: str) -> asyncio.Lock:
    """Return one lock per user and purpose in the running loop, for handlers that aiogram runs concurrently."""
    return _locks.setdefault((asyncio.get_running_loop(), state.key, name), asyncio.Lock())


async def get_mode(state: FSMContext) -> dict | None:
    return (await state.get_data()).get("mode")


async def end_mode(state: FSMContext) -> None:
    # set_state(None) keeps the FSM data, so that the search and tag screens stay usable.
    await state.set_state(None)
    # update_data reads and rewrites all the data, so skip it when a concurrent handler could be overwritten for nothing.
    if await get_mode(state):
        await state.update_data(mode=None)


async def start_mode(bot, state: FSMContext, kind: str, vid: int, chat: int, msg: int, ref: tuple[int, int] | None = None,
                     ask: str | None = None) -> None:
    """Start a wait mode that replaces any other; chat/msg is the prompt, ref the screen to refresh afterwards."""
    seconds = getattr(settings, TIMEOUT[kind])
    token = time.time_ns()
    await state.set_state(_KIND_STATE[kind])
    mode = {"kind": kind, "vid": vid, "chat": chat, "msg": msg, "ref": list(ref) if ref else None,
            "ask": ask or f"{kind}_ask", "token": token, "deadline": time.time() + seconds}
    if kind == "note":
        mode["op"] = "append" if ask == "note_append" else "replace"
    await state.update_data(mode=mode)
    task = asyncio.create_task(_expire(bot, state, token, seconds))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _prompt_head(kind: str, vid: int, ask: str | None) -> str:
    return t(DEFAULT_LANG, ask or f"{kind}_ask", id=vid)


async def start_input(message: Message, bot, state: FSMContext, kind: str, vid: int, ask: str,
                      ref: tuple[int, int] | None = None) -> None:
    """Send the prompt for a note, tag or question text and wait for it; a question has no video, so vid is 0."""
    minutes = max(1, math.ceil(getattr(settings, TIMEOUT[kind]) / 60))
    wait = t(DEFAULT_LANG, "mode_wait", n=minutes, word=plural(minutes, t(DEFAULT_LANG, "plural_minute")))
    # A double tap runs two of these at once, and the second must close the first one's prompt.
    async with user_lock(state, "prompt"):
        sent = await message.answer(f"{_prompt_head(kind, vid, ask)}\n{wait}", reply_markup=ui.cancel_kb(vid, ask))
        await cancel_input(bot, state)
        await start_mode(bot, state, kind, vid, sent.chat.id, sent.message_id, ref=ref, ask=ask)


async def close_prompt(bot, m: dict, key: str | None = None) -> None:
    """Replace the prompt with the outcome, or without a key leave just its question and no buttons."""
    # A search wait saved by an earlier version: its prompt was the Find screen, so only the Cancel button goes.
    if m["kind"] == "search":
        await ui.edit_markup(bot, m["chat"], m["msg"], None)
        return
    vid = m["vid"]
    text = t(DEFAULT_LANG, key, id=vid) if key else _prompt_head(m["kind"], vid, m.get("ask"))
    markup = None
    if key:
        expired = key.endswith("_timeout")
        markup = ui.again_kb(vid, m.get("ask") or f"{m['kind']}_ask") if expired else ui.video_kb(vid)
    await ui.try_edit(bot, m["chat"], m["msg"], text, markup)


async def cancel_input(bot, state: FSMContext) -> None:
    """End the active wait mode because the user started something else."""
    m = await get_mode(state)
    await end_mode(state)
    if m:
        await close_prompt(bot, m, f"{m['kind']}_timeout" if time.time() > m["deadline"] else f"{m['kind']}_cancel")


async def skipping(message: Message, state: FSMContext) -> bool:
    """Tell whether this text is a leftover part of a note that was refused as too long."""
    until = (await state.get_data()).get("skip_until") or 0
    return time.time() < until and not extract_links(message.text or "", message.entities)


async def skip_tail(state: FSMContext) -> None:
    """Drop the next parts of a text that Telegram split, for a few seconds."""
    await state.update_data(skip_until=time.time() + SKIP_SECONDS)


async def _expire(bot, state: FSMContext, token: int, seconds: float) -> None:
    try:
        await asyncio.sleep(seconds)
        m = await get_mode(state)
        if m and m["token"] == token:
            await end_mode(state)
            await close_prompt(bot, m, f"{m['kind']}_timeout")
    except Exception as e:
        log.warning("mode timeout failed: %s", type(e).__name__)


async def _searching(message: Message, state: FSMContext) -> Message:
    """End any wait mode and send the message that a list will replace."""
    await end_mode(state)
    return await message.answer(t(DEFAULT_LANG, "searching"))


async def open_tag_index(message: Message, api: ApiClient, state: FSMContext, bot) -> None:
    sent = await _searching(message, state)
    await results.show_tag_index(bot, api, state, message.from_user.id, sent.chat.id, sent.message_id)


async def open_results(message: Message, api: ApiClient, state: FSMContext, bot, q: str | None, hint: str | None = None,
                       errors: bool = False, tg: int | None = None) -> None:
    """End any wait mode, send a new message and turn it into the result list.

    tg names the user when message is the bot's own, as under a pressed button.
    """
    sent = await _searching(message, state)
    await results.show_results(bot, api, state, tg or message.from_user.id, sent.chat.id, sent.message_id, q, hint=hint,
                               errors=errors)


async def expire_input(message: Message, bot, state: FSMContext, m: dict) -> None:
    """Close an input whose timer was lost with a restart, and say so below, where the user is looking."""
    kind = m["kind"]
    await end_mode(state)
    await close_prompt(bot, m, f"{kind}_timeout")
    # A message with a link is taken as a video, which is answer enough.
    if not extract_links(message.text or message.caption or "", message.entities or message.caption_entities):
        again = ui.again_kb(m["vid"], m.get("ask") or f"{kind}_ask")
        await ui.try_answer(message, t(DEFAULT_LANG, f"{kind}_timeout"), again)


async def remember_note(store, tg: int, vid: int, old: str | None) -> int | None:
    """Keep the replaced note and return its version, or None if it could not be kept."""
    try:
        return await store.set_prev_note(tg, vid, old)
    # The note is already changed, so a storage failure only costs the return button.
    except Exception as e:
        log.warning("previous note not kept: %s", type(e).__name__)
        return None


async def _resume(bot, state: FSMContext, m: dict) -> None:
    """Wait again after a failed save, unless the user has started another input meanwhile."""
    if await get_mode(state):
        await close_prompt(bot, m)
        return
    await start_mode(bot, state, m["kind"], m["vid"], m["chat"], m["msg"], ref=m.get("ref"), ask=m.get("ask"))
    await ui.edit_markup(bot, m["chat"], m["msg"], ui.cancel_kb(m["vid"], m.get("ask") or f"{m['kind']}_ask"))


class _Refused(Exception):
    """The text cannot be saved; the message says why and the input stays open."""


async def _write_note(api: ApiClient, store, tg: int, m: dict, text: str):
    """Save the note; return the video, the confirmation and its keyboard."""
    vid = m["vid"]
    old = (await api.get_video(tg, vid)).get("user_note")
    note = text.strip()
    if m.get("op") == "append" and old:
        room = max(NOTE_MAX - len(old) - 1, 0)
        if len(note) > room:
            raise _Refused(t(DEFAULT_LANG, "note_no_room", n=room, word=plural(room, t(DEFAULT_LANG, "plural_char"))))
        note = f"{old}\n{note}" if note else old
    v = await api.patch_note(tg, vid, note or None)
    ver = await remember_note(store, tg, vid, old)
    # A first note has nothing to return to.
    return v, t(DEFAULT_LANG, "note_saved", id=vid), ui.restore_kb(vid, ver if old else None)


async def _write_tags(api: ApiClient, store, tg: int, m: dict, text: str):
    names = [x.strip() for x in text.split(",") if x.strip()]
    v = await api.patch_tags(tg, m["vid"], names, [])
    tags = Raw(", ".join(esc(x) for x in normalize_tags(names)))
    return v, t(DEFAULT_LANG, "tags_added", id=m["vid"], tags=tags), ui.video_kb(m["vid"])


_WRITE = {"note": _write_note, "tag": _write_tags}


async def _refresh(bot, state: FSMContext, m: dict, v: dict) -> None:
    """Redraw the screen the input was started from."""
    if m["kind"] == "note":
        await ui.redraw_view(bot, state, v)
        return
    screen = (await state.get_data()).get("tags")
    if m.get("ref") and screen and screen["vid"] == v["id"]:
        await state.update_data(tags={"vid": v["id"], "names": ui.tag_names(v)})
        await ui.try_edit(bot, m["ref"][0], m["ref"][1], ui.tags_text(v), ui.tags_kb(v))


async def save_input(message: Message, api: ApiClient, bot, state: FSMContext, store, m: dict, text: str, tg: int) -> None:
    """Save the text of a closed note or tag input of user tg and answer below message."""
    # One change of a video at a time: a note save reads the note it replaces, so a parallel one would lose text.
    async with user_lock(state, f"{m['kind']}:{m['vid']}"):
        await _save_locked(message, api, bot, state, store, m, text, tg)


async def _save_locked(message: Message, api: ApiClient, bot, state: FSMContext, store, m: dict, text: str,
                       tg: int) -> None:
    kind, vid = m["kind"], m["vid"]
    await ui.edit_markup(bot, m["chat"], m["msg"], None)
    status = await ui.try_answer(message, t(DEFAULT_LANG, f"{kind}_saving"))
    try:
        v, answer, markup = await _WRITE[kind](api, store, tg, m, text)
    except _Refused as e:
        failure = str(e)
    except BotApiError as e:
        log.warning("mode save failed: status=%s code=%s", e.status, e.code)
        if e.code == "not_found":
            await close_prompt(bot, m)
            await ui.report(message, bot, status, t(DEFAULT_LANG, "mode_gone", id=vid))
            return
        # The API answers invalid_request when a name or the number of names is over the request schema's limits.
        if e.code in ("invalid_tags", "empty_patch") or (kind == "tag" and e.code == "invalid_request"):
            failure = t(DEFAULT_LANG, "cmd_invalid_tags")
        else:
            reason = "unavailable" if e.status >= 500 or e.status == 0 else "failed"
            failure = t(DEFAULT_LANG, f"{kind}_save_{reason}", id=vid)
    # Without this the status would stay at "saving" and the typed text would be lost without a word.
    except Exception as e:
        log.error("mode save crashed: %s", type(e).__name__)
        failure = t(DEFAULT_LANG, f"{kind}_save_failed", id=vid)
    else:
        await close_prompt(bot, m)
        await ui.report(message, bot, status, answer, markup)
        await _refresh(bot, state, m, v)
        return
    await ui.report(message, bot, status, failure, ui.video_kb(vid))
    await _resume(bot, state, m)


# Commands and the bottom buttons are never input.
_NOT_INPUT = F.text.startswith("/") | F.text.in_({ui.MENU_ARCHIVE, ui.MENU_TAGS, ui.MENU_FIND})


# An earlier version waited for a search word in this state; any message ends it and is then handled as usual.
@router.message(StateFilter("Mode:search"))
@router.message(StateFilter(Mode.note, Mode.tag, Mode.ask), _NOT_INPUT)
async def on_command_in_mode(message: Message, bot, state: FSMContext) -> None:
    """Cancel the wait mode and raise SkipHandler, so that the command still runs."""
    await cancel_input(bot, state)
    raise SkipHandler


@router.message(StateFilter(Mode.note, Mode.tag, Mode.ask), F.text, ~_NOT_INPUT)
async def on_mode_text(message: Message, api: ApiClient, bot, state: FSMContext, store) -> None:
    text = message.text or ""
    # Parts of one long text are handled concurrently, so only one of them at a time may take the input.
    async with user_lock(state, "input"):
        m = await get_mode(state)
        if not m:
            if await skipping(message, state):
                return
            # The state can outlive its data if Redis was cleared, so behave as if there is no mode.
            await state.set_state(None)
            raise SkipHandler
        kind = m["kind"]
        # The timeout task dies with a restart, so the deadline is checked here too.
        if time.time() > m["deadline"]:
            # The other parts of a long text must not become searches.
            if len(text) > NOTE_MAX:
                await skip_tail(state)
            await expire_input(message, bot, state, m)
            # A link is still taken as a video; other text was meant for the input and must not become a search.
            if extract_links(text, message.entities):
                raise SkipHandler
            return
        if extract_links(text, message.entities) and not re.sub(r"https?://\S+", "", text).strip():
            await end_mode(state)
            await close_prompt(bot, m, f"{kind}_link")
            # SkipHandler lets on_text take the links as new videos.
            raise SkipHandler
        if kind == "ask":
            if await skipping(message, state):
                return
            if len(text.strip()) > ASK_MAX:
                # The input stays open, so the other parts of a very long text must not become the question.
                if len(text) > NOTE_MAX:
                    await skip_tail(state)
                await ui.try_answer(message, t(DEFAULT_LANG, "ask_too_long", n=ASK_MAX))
                return
        too_long = kind == "note" and len(text) > NOTE_MAX
        if too_long:
            await skip_tail(state)
        # The input is closed before anything is sent, so that no button or later text can act on it during the save.
        await end_mode(state)
    if too_long:
        await ui.try_answer(message, t(DEFAULT_LANG, "note_too_long"), ui.video_kb(m["vid"]))
        await close_prompt(bot, m)
    elif kind == "ask":
        await close_prompt(bot, m)
        await ask.send(message, api, bot, state, message.from_user.id, text.strip())
    else:
        await save_input(message, api, bot, state, store, m, text, message.from_user.id)
