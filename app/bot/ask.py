"""A question about the archive: send it, wait for the answer and show it in the waiting message."""

import asyncio
import logging
import math
import time

from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, Message

from app.bot import ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.messages import DEFAULT_LANG, cut, esc, plural, t
from app.config import settings
from app.shared.search import search_query

log = logging.getLogger("macalla.bot")
POLL_SECONDS = 2.0
QUESTION_SHOWN = 200
# Leaves room in one Telegram message for the question and the notes around the answer.
ANSWER_SHOWN = 3500
BUTTONS = 10
# Keep strong references to the waiting tasks, because asyncio holds tasks only weakly.
_tasks: set[asyncio.Task] = set()


async def remembered(state: FSMContext, chat: int, msg: int) -> str | None:
    """Return the question whose buttons this message shows."""
    return ((await state.get_data()).get("asks") or {}).get(f"{chat}:{msg}")


async def _remember(state: FSMContext, message: Message | None, question: str) -> None:
    if not message:
        return
    asks = {**((await state.get_data()).get("asks") or {}), f"{message.chat.id}:{message.message_id}": question}
    await state.update_data(asks=dict(list(asks.items())[-ui.MAX_VIEWS:]))


def _wait_text(seconds: int) -> str:
    hours, minutes = divmod(max(math.ceil(seconds / 60), 1), 60)
    parts = [t(DEFAULT_LANG, "wait_hours", n=hours)] if hours else []
    if minutes:
        parts.append(t(DEFAULT_LANG, "wait_minutes", n=minutes))
    return " ".join(parts)


def _refusal(e: BotApiError) -> str | None:
    """Return why the question was refused, or None for a failure that is worth asking again."""
    if e.code == "daily_limit":
        limit = settings.ask_daily_limit
        return t(DEFAULT_LANG, "ask_daily", limit=limit, word=plural(limit, t(DEFAULT_LANG, "plural_question")),
                 wait=_wait_text(e.retry_after or 60))
    if e.code == "question_pending":
        return t(DEFAULT_LANG, "ask_pending")
    if e.code == "archive_empty":
        return t(DEFAULT_LANG, "ask_empty_archive")
    if e.status == 0 or e.status >= 500:
        return None
    return ui.error_text(e)


async def _show(message: Message, bot, state: FSMContext, status: Message | None, question: str, text: str,
                markup: InlineKeyboardMarkup | None = None) -> None:
    shown = await ui.report(message, bot, status, text, markup)
    # The buttons of this message need the question, which does not fit into callback_data.
    await _remember(state, shown, question)


async def _failed(message: Message, bot, state: FSMContext, status: Message | None, question: str) -> None:
    kb = ui.keyboard([ui.text_button("btn_ask_again", a="aa")])
    await _show(message, bot, state, status, question, t(DEFAULT_LANG, "ask_failed"), kb)


async def _poll(api: ApiClient, tg: int, question_id: int) -> dict | None:
    """Return the finished question, or None if the wait ran out."""
    deadline = time.monotonic() + settings.bot_ask_wait
    while True:
        await asyncio.sleep(POLL_SECONDS)
        try:
            q = await api.get_question(tg, question_id)
            if q.get("status") != "pending":
                return q
        # One failed poll says nothing about the answer, so keep asking until the deadline.
        except BotApiError as e:
            log.warning("question %s poll failed: status=%s code=%s", question_id, e.status, e.code)
        if time.monotonic() >= deadline:
            return None


def _partial(q: dict) -> list[str]:
    """Return the lines that say how much of the archive was read, if not all of it."""
    used, total = q.get("used") or 0, q.get("total") or 0
    return ["", t(DEFAULT_LANG, "ask_partial", used=used, total=total)] if used < total else []


async def _not_found(message: Message, api: ApiClient, bot, state: FSMContext, tg: int, status, question: str,
                     q: dict) -> None:
    try:
        has_hits = bool((await api.search(tg, search_query(question), 1))["total"])
    # The button is an extra: without the check it is not offered.
    except BotApiError as e:
        log.warning("search check failed: status=%s code=%s", e.status, e.code)
        has_hits = False
    kb = ui.keyboard([ui.text_button("btn_search_text", a="as")]) if has_hits else None
    lines = [t(DEFAULT_LANG, "ask_not_found" if has_hits else "ask_not_found_empty"), *_partial(q)]
    await _show(message, bot, state, status, question, "\n".join(lines), kb)


async def _deliver(message: Message, api: ApiClient, bot, state: FSMContext, tg: int, status, question: str,
                   question_id: int) -> None:
    try:
        q = await _poll(api, tg, question_id)
        if not q or q.get("status") != "done":
            await _failed(message, bot, state, status, question)
        elif not q.get("found"):
            await _not_found(message, api, bot, state, tg, status, question, q)
        else:
            lines = [t(DEFAULT_LANG, "ask_question", q=cut(question, QUESTION_SHOWN, collapse=True)), "",
                     esc(cut(q["answer"], ANSWER_SHOWN)), *_partial(q)]
            # Its buttons carry video numbers, so the question need not be remembered.
            await ui.report(message, bot, status, "\n".join(lines), ui.numbers_kb((q.get("video_ids") or [])[:BUTTONS]))
    except Exception as e:
        log.error("question %s not shown: %s", question_id, type(e).__name__)
        await _failed(message, bot, state, status, question)


async def send(message: Message, api: ApiClient, bot, state: FSMContext, tg: int, question: str) -> None:
    """Send a waiting message, ask the question and turn the message into the outcome in the background."""
    status = await ui.try_answer(message, t(DEFAULT_LANG, "ask_waiting"))
    try:
        question_id = (await api.ask(tg, question))["id"]
    except BotApiError as e:
        log.warning("ask failed: status=%s code=%s", e.status, e.code)
        if text := _refusal(e):
            await ui.report(message, bot, status, text)
        else:
            await _failed(message, bot, state, status, question)
        return
    # The wait runs on its own, so that a pressed button is answered at once.
    task = asyncio.create_task(_deliver(message, api, bot, state, tg, status, question, question_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
