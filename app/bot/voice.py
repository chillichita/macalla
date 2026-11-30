"""Voice messages: send them to be recognized, then act on the phrase by its first word and the input that is open."""

import asyncio
import logging
import re
import time

from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, Message

from app.bot import actions, ask, modes, ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.messages import (
    VOICE_ASK,
    VOICE_FIND,
    cut,
    lang,
    t,
    use_lang,
    wait_text,
)
from app.config import settings
from app.shared.schemas import ASK_MAX, DEFAULT_LANGUAGE

log = logging.getLogger("macalla.bot")
POLL_SECONDS = 1.5
PHRASE_SHOWN = 1000
# The actions of the buttons under a phrase: ask, find, save into the open input, cancel.
BUTTONS = ("va", "vf", "vs", "vc")
# Keep strong references to the waiting tasks, because asyncio holds tasks only weakly.
_tasks: set[asyncio.Task] = set()


def _recognized(phrase: str) -> str:
    return t(lang(), "voice_recognized", text=cut(phrase, PHRASE_SHOWN))


def _query(text: str) -> str:
    # Speech recognition ends a phrase with a dot, which would hide a video number.
    return text.rstrip(" .!?…")[: ASK_MAX + 1]


def _refusal(e: BotApiError) -> str:
    if e.code == "voice_too_large":
        return t(lang(), "voice_too_big")
    if e.code == "voice_limit":
        wait = wait_text(lang(), e.retry_after or 60)
        return t(lang(), "voice_limit", limit=settings.voice_hour_limit, wait=wait)
    return t(lang(), "voice_failed")


async def _waiting(store, status: Message | None, ended: bool = False) -> None:
    """Note that this message waits for a recognition, or that it no longer does."""
    if not status:
        return
    try:
        await (store.end_waiting if ended else store.add_waiting)(status.chat.id, status.message_id)
    # The note only matters after a restart, so its failure must not cost the recognition.
    except Exception as e:
        log.warning("voice waiting note failed: %s", type(e).__name__)


async def close_interrupted(bot, store) -> None:
    """Turn the messages that an earlier run left waiting into the failure text."""
    try:
        for chat, msg in await store.take_waiting():
            use_lang(await store.get_lang(chat) or DEFAULT_LANGUAGE)
            await ui.try_edit(bot, chat, msg, t(lang(), "voice_failed"))
    # The bot must start even if these messages cannot be closed.
    except Exception as e:
        log.warning("interrupted voice messages not closed: %s", type(e).__name__)


async def take(message: Message, api: ApiClient, bot, state: FSMContext, store) -> None:
    """Check a voice message, send it to be recognized and wait for the text in the background."""
    m = await modes.get_mode(state)
    if m and m["kind"] in modes.TIMEOUT and time.time() > m["deadline"]:
        await modes.expire_input(message, bot, state, m)
        return
    voice = message.voice
    if voice.duration > settings.voice_max_seconds:
        await ui.try_answer(message, t(lang(), "voice_too_long", n=settings.voice_max_seconds))
        return
    if (voice.file_size or 0) > settings.voice_max_bytes:
        await ui.try_answer(message, _refusal(BotApiError(413, "voice_too_large")))
        return
    status = await ui.try_answer(message, t(lang(), "voice_working"))
    await _waiting(store, status)
    try:
        audio = await bot.download(voice)
        voice_id = (await api.post_voice(message.from_user.id, audio.read()))["id"]
    except BotApiError as e:
        log.warning("voice refused: status=%s code=%s", e.status, e.code)
        await ui.report(message, bot, status, _refusal(e))
        await _waiting(store, status, ended=True)
        return
    # The download error text holds the file address with the bot token, so only the type is logged.
    except Exception as e:
        log.warning("voice download failed: %s", type(e).__name__)
        await ui.report(message, bot, status, t(lang(), "voice_failed"))
        await _waiting(store, status, ended=True)
        return
    # The phrase belongs to the input that was open when it was said.
    sent_in = m["token"] if m else None
    task = asyncio.create_task(_deliver(message, api, bot, state, store, status, voice_id, sent_in))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _poll(api: ApiClient, tg: int, voice_id: str) -> dict | None:
    """Return the finished recognition, or None if the wait ran out."""
    deadline = time.monotonic() + settings.bot_voice_wait
    while True:
        await asyncio.sleep(POLL_SECONDS)
        try:
            result = await api.get_voice(tg, voice_id)
            if result.get("status") != "pending":
                return result
        # One failed poll says nothing about the text, so keep asking until the deadline.
        except BotApiError as e:
            log.warning("voice poll failed: status=%s code=%s", e.status, e.code)
        if time.monotonic() >= deadline:
            return None


async def _deliver(message: Message, api: ApiClient, bot, state: FSMContext, store, status, voice_id: str,
                   sent_in: int | None) -> None:
    try:
        result = await _poll(api, message.from_user.id, voice_id)
        if not result or result.get("status") != "done":
            await ui.report(message, bot, status, t(lang(), "voice_failed"))
        elif not (phrase := (result.get("text") or "").strip()):
            await ui.report(message, bot, status, t(lang(), "voice_unclear"))
        else:
            await _act(message, api, bot, state, store, status, phrase, sent_in)
    except Exception as e:
        log.error("voice not handled: %s", type(e).__name__)
        await ui.report(message, bot, status, t(lang(), "voice_failed"))
    # Not in a finally block: a task cancelled at shutdown must leave its note for the next start.
    await _waiting(store, status, ended=True)


async def _offer(message: Message, bot, store, status, phrase: str, question: str, markup: InlineKeyboardMarkup,
                 token: int | None = None) -> None:
    shown = await ui.report(message, bot, status, f"{_recognized(phrase)}\n{question}", markup)
    # A phrase does not fit into callback_data.
    if shown:
        await store.set_phrase(shown.chat.id, shown.message_id, {"text": phrase, "token": token})


async def _act(message: Message, api: ApiClient, bot, state: FSMContext, store, status, phrase: str,
               sent_in: int | None) -> None:
    tg = message.from_user.id
    # A question takes the phrase at once, so its input is closed before anything else can act on it.
    async with modes.user_lock(state, "input"):
        m = await modes.get_mode(state)
        here = m if m and m["token"] == sent_in else None
        if here and here["kind"] == "ask":
            await modes.end_mode(state)
    if here and here["kind"] in ("note", "tag"):
        question = t(lang(), f"voice_save_{here['kind']}", id=here["vid"])
        kb = ui.keyboard([ui.text_button("btn_save", a="vs"), ui.text_button("btn_cancel", a="vc")])
        await _offer(message, bot, store, status, phrase, question, kb, here["token"])
        return
    if here:
        await ui.report(message, bot, status, _recognized(phrase))
        await modes.close_prompt(bot, here)
        await ask.send(message, api, bot, state, tg, phrase[:ASK_MAX])
        return
    first = re.match(r"\W*(\w+)\W*(.*)", phrase, re.S)
    word, rest = (first[1].lower(), first[2].strip()) if first else ("", "")
    command = "find" if word in VOICE_FIND else "ask" if word in VOICE_ASK else None
    # Nothing runs by itself if the phrase was meant for an input that is gone, or if an input was opened since.
    if command and sent_in is None and not m:
        if not re.search(r"\w", rest):
            await ui.report(message, bot, status, f"{_recognized(phrase)}\n{t(lang(), f'voice_repeat_{command}')}")
            return
        await ui.report(message, bot, status, _recognized(phrase))
        if command == "ask":
            await ui.guard(message, actions.open_ask(message, api, bot, state, tg, rest))
            return
        await modes.cancel_input(bot, state)
        await ui.guard(message, modes.open_results(message, api, state, bot, _query(rest)))
        return
    kb = ui.keyboard([ui.text_button("btn_ask", a="va"), ui.text_button("btn_find", a="vf")],
                     [ui.text_button("btn_cancel", a="vc")])
    await _offer(message, bot, store, status, phrase, t(lang(), "voice_what"), kb)


async def press(c) -> None:
    """Handle a button under a recognized phrase; c is the context of the pressed button."""
    action, message = c.cb.a, c.cq.message
    phrase = await c.store.take_phrase(c.chat, c.msg)
    if not phrase:
        await c.ack(t(lang(), "toast_stale_voice"))
        return
    text, token = phrase["text"], phrase["token"]
    async with modes.user_lock(c.state, "input"):
        m = await modes.get_mode(c.state)
        mine = m if m and m["token"] == token else None
        if action in ("vs", "vc") and mine:
            await modes.end_mode(c.state)
    if action == "vc":
        await ui.edit(c.bot, c.chat, c.msg, t(lang(), "voice_cancelled"), None)
        if mine:
            await modes.close_prompt(c.bot, mine, f"{mine['kind']}_cancel")
        return
    if action == "vs" and not mine:
        await c.ack(t(lang(), "toast_stale_voice"))
        await ui.edit_markup(c.bot, c.chat, c.msg, None)
        return
    await ui.edit(c.bot, c.chat, c.msg, _recognized(text), None)
    if action == "va":
        await actions.open_ask(message, c.api, c.bot, c.state, c.tg, text[:ASK_MAX])
    elif action == "vf":
        await modes.cancel_input(c.bot, c.state)
        await ui.guard(message, modes.open_results(message, c.api, c.state, c.bot, _query(text), tg=c.tg))
    elif time.time() > mine["deadline"]:
        key = f"{mine['kind']}_timeout"
        await modes.close_prompt(c.bot, mine, key)
        await ui.try_answer(message, t(lang(), key), ui.again_kb(mine["vid"], mine["ask"]))
    else:
        # Speech recognition ends a phrase with a dot, which is not part of a tag.
        value = text.removesuffix(".") if mine["kind"] == "tag" else text
        await modes.save_input(message, c.api, c.bot, c.state, c.store, mine, value, c.tg)
