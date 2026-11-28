import asyncio
import logging
import re
import time

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from app.bot import ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import extract_links
from app.bot.messages import DEFAULT_LANG, Raw, esc, t
from app.config import settings
from app.shared.schemas import NOTE_MAX

log = logging.getLogger("macalla.bot")
router = Router()
# Keep strong references to the timeout tasks, because asyncio holds tasks only weakly.
_tasks: set[asyncio.Task] = set()


# FSM data keys: "mode" is the active wait, "tags" the names fixed when the tag screen opened, "search" the last query.
class Mode(StatesGroup):
    note = State()
    tag = State()
    search = State()


_KIND_STATE = {"note": Mode.note, "tag": Mode.tag, "search": Mode.search}
TIMEOUT = {"note": "bot_note_timeout", "tag": "bot_tag_timeout", "search": "bot_search_timeout"}


async def get_mode(state: FSMContext) -> dict | None:
    return (await state.get_data()).get("mode")


async def end_mode(state: FSMContext) -> None:
    # set_state(None) keeps the FSM data, so that the search and tag screens stay usable.
    await state.set_state(None)
    await state.update_data(mode=None)


async def start_mode(bot, state: FSMContext, kind: str, vid: int, chat: int, msg: int, ref: tuple[int, int] | None = None) -> None:
    """Start a wait mode that replaces any other; chat/msg is the prompt, ref the screen to refresh afterwards."""
    seconds = getattr(settings, TIMEOUT[kind])
    token = time.time_ns()
    await state.set_state(_KIND_STATE[kind])
    await state.update_data(mode={"kind": kind, "vid": vid, "chat": chat, "msg": msg, "ref": list(ref) if ref else None,
                                  "token": token, "deadline": time.time() + seconds})
    task = asyncio.create_task(_expire(bot, state, token, seconds))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def close_prompt(bot, m: dict, key: str, **kw) -> None:
    # The search prompt is the Find screen itself, so it stays as is.
    if m["kind"] != "search":
        await ui.edit(bot, m["chat"], m["msg"], t(DEFAULT_LANG, key, **kw), None)


async def _expire(bot, state: FSMContext, token: int, seconds: float) -> None:
    try:
        await asyncio.sleep(seconds)
        m = await get_mode(state)
        if m and m["token"] == token:
            await end_mode(state)
            await close_prompt(bot, m, f"{m['kind']}_timeout")
    except Exception as e:
        log.warning("mode timeout failed: %s", type(e).__name__)


async def open_results(message: Message, api: ApiClient, state: FSMContext, bot, q: str | None) -> None:
    """End any wait mode, send a new message and turn it into the result list."""
    await end_mode(state)
    sent = await message.answer(t(DEFAULT_LANG, "searching"))
    await ui.show_results(bot, api, state, message.from_user.id, sent.chat.id, sent.message_id, q)


async def open_find(message: Message, state: FSMContext, bot) -> None:
    sent = await message.answer(ui.find_text(), reply_markup=ui.back_kb())
    await start_mode(bot, state, "search", 0, sent.chat.id, sent.message_id)


async def _save(message: Message, bot, state: FSMContext, m: dict, call) -> dict | None:
    """Await the save and close the mode, or answer the error and return None."""
    try:
        v = await call
    except BotApiError as e:
        if e.code == "not_found":
            await end_mode(state)
            await close_prompt(bot, m, "mode_gone", id=m["vid"])
        # Stay in the mode, so that the user can try again.
        elif e.code in ("invalid_tags", "empty_patch"):
            await message.answer(t(DEFAULT_LANG, "cmd_invalid_tags"))
        else:
            log.warning("mode save failed: status=%s code=%s", e.status, e.code)
            await message.answer(t(DEFAULT_LANG, "err_unavailable" if e.status >= 500 or e.status == 0 else "err_internal"))
        return None
    await end_mode(state)
    await close_prompt(bot, m, f"{m['kind']}_got", id=m["vid"])
    return v


async def _on_note(message: Message, api: ApiClient, bot, state: FSMContext, m: dict, text: str) -> None:
    if len(text) > NOTE_MAX:
        await message.answer(t(DEFAULT_LANG, "cmd_note_too_long"))
        return
    v = await _save(message, bot, state, m, api.patch_note(message.from_user.id, m["vid"], text.strip() or None))
    if v is None:
        return
    await message.answer(t(DEFAULT_LANG, "note_saved", id=m["vid"]))
    if m.get("ref"):
        await ui.show_card(bot, m["ref"][0], m["ref"][1], v)


async def _on_tag(message: Message, api: ApiClient, bot, state: FSMContext, m: dict, text: str) -> None:
    vid = m["vid"]
    names = [x.strip() for x in text.split(",") if x.strip()]
    v = await _save(message, bot, state, m, api.patch_tags(message.from_user.id, vid, names, []))
    if v is None:
        return
    await message.answer(t(DEFAULT_LANG, "tags_added", id=vid, tags=Raw(", ".join(esc(x) for x in names))))
    screen = (await state.get_data()).get("tags")
    if m.get("ref") and screen and screen["vid"] == vid:
        merged = list(dict.fromkeys(screen["names"] + ui.tag_names(v)))
        await state.update_data(tags={"vid": vid, "names": merged})
        await ui.edit(bot, m["ref"][0], m["ref"][1], ui.tags_text(vid, merged), ui.tags_kb(vid, merged, set(ui.tag_names(v))))


async def _on_search(message: Message, api: ApiClient, bot, state: FSMContext, m: dict, text: str) -> None:
    await open_results(message, api, state, bot, text.strip()[:200])


_ON_TEXT = {"note": _on_note, "tag": _on_tag, "search": _on_search}


@router.message(StateFilter(Mode.note, Mode.tag, Mode.search), F.text.startswith("/"))
async def on_command_in_mode(message: Message, bot, state: FSMContext) -> None:
    """Cancel the wait mode and raise SkipHandler, so that the command still runs."""
    m = await get_mode(state)
    await end_mode(state)
    if m:
        await close_prompt(bot, m, f"{m['kind']}_cancel")
    raise SkipHandler


@router.message(StateFilter(Mode.note, Mode.tag, Mode.search), F.text)
async def on_mode_text(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    m = await get_mode(state)
    # The state can outlive its data if Redis was cleared, so behave as if there is no mode.
    if not m:
        await state.set_state(None)
        raise SkipHandler
    kind = m["kind"]
    # The timeout task dies with a restart, so the deadline is checked here too.
    if time.time() > m["deadline"]:
        await end_mode(state)
        await close_prompt(bot, m, f"{kind}_timeout")
        raise SkipHandler
    text = message.text or ""
    if extract_links(text, message.entities) and not re.sub(r"https?://\S+", "", text).strip():
        await end_mode(state)
        await close_prompt(bot, m, f"{kind}_link")
        # SkipHandler lets on_text take the links as new videos.
        raise SkipHandler
    await _ON_TEXT[kind](message, api, bot, state, m, text)
