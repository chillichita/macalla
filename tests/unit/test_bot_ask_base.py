"""A bot wired the way main() wires it, with a fake Telegram and a fake API, for the test_bot_ask_* files."""

import asyncio
import datetime
import itertools
import sys
import time
from contextlib import contextmanager
from types import SimpleNamespace

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageReplyMarkup,
    EditMessageText,
    SendMessage,
    SetMyCommands,
)
from aiogram.types import (
    CallbackQuery,
    Chat,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from bot_support import ALLOWED, api_error

from unit.test_bot_search_results import SApi
from unit.test_bot_ux_a_base import (
    FakeKv,
    Msg,
    buttons,
    lines,
    patch_settings,
    plain,
    rows,
)

REAL_SLEEP = asyncio.sleep
REAL_MONOTONIC = time.monotonic
DATE = datetime.datetime(2025, 1, 1)
# A sleep this long is a timeout that must stay pending; shorter ones pass at once.
PARKED_FROM = 60

QUESTION = "что приготовить на ужин"
ASK = "Спросить архив"
ASK_AGAIN = "Спросить ещё раз"
SEARCH_TEXT = "Искать по тексту"
CANCEL = "Отмена"
WRITE_AGAIN = "Написать заново"
PROMPT = ["Напишите вопрос по своему архиву: отвечу словами и назову номера видео.", "Жду 5 минут"]
WAITING = ["⏳ Ищу ответ в архиве…", "Если ответа не будет 2 минуты, спросите ещё раз."]
NOT_FOUND = "В резюме и заметках не нашёл."
NOT_FOUND_AT_ALL = "В резюме и заметках не нашёл. Спросите по-другому или напишите слово для поиска."
FAILED = "❗ Не получилось ответить. Спросите ещё раз через минуту."
DAILY = "❗ Лимит: 50 вопросов за 24 часа. Следующий можно задать через 3 ч 20 мин."
RATE = "❗ Лимит запросов. Подождите 42 с"
STILL_ANSWERING = "❗ Ещё отвечаю на прошлый вопрос. Дождитесь ответа и спросите снова."
NOTHING_TO_ASK = "Спрашивать пока не о чем: нет готовых видео и заметок. Пришлите ссылку на TikTok."
TOO_LONG = "❗ Вопрос слишком длинный: не больше 1000 символов. Напишите короче."
CANCELLED = "Вопрос не задан: отменено."
TIMED_OUT = "❗ Вопрос не задан: время ожидания вышло."
LINK_SENT = "❗ Вопрос не задан: вы прислали ссылку, сохраняю её как новое видео."
NOT_TEXT = "Жду вопрос. Напишите или скажите его, либо нажмите «Отмена» выше."
DEAD_CANCEL = "❗ Время ввода вышло, вопрос не задан."


def reply(status="done", *, found=True, answer="Сварите борщ #4.", ids=(4,), used=1, total=1, reason=None) -> dict:
    """Return the fields of GET /api/questions/{id} besides id and question."""
    done = status == "done"
    return {
        "status": status, "error_reason": reason, "found": found if done else None,
        "answer": answer if done else None, "video_ids": list(ids) if done else None,
        "used": used if done else None, "total": total if done else None,
    }


PENDING = reply("pending")


class AskApi(SApi):
    """Each poll takes the next of replies, and the last one repeats."""

    def __init__(self, *videos, owner=ALLOWED):
        super().__init__(*videos, owner=owner)
        # Entries are (telegram_id, question) of accepted questions and (telegram_id, question_id) of polls.
        self.asked: list[tuple] = []
        self.polled: list[tuple] = []
        self.replies = [reply()]
        self.questions: dict[int, str] = {}

    async def ask(self, tg, question):
        await self._call("ask", tg, question)
        if not question.strip() or len(question) > 1000:
            raise api_error("invalid_request", 422)
        qid = 700 + len(self.asked)
        self.asked.append((tg, question))
        self.questions[qid] = question
        return {"id": qid}

    async def get_question(self, tg, qid):
        self.polled.append((tg, qid))
        await self._call("get_question", tg, qid)
        current = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return {"id": qid, "question": self.questions[qid], **current}

    async def list_tags(self, tg, limit=10, offset=0):
        await self._call("list_tags", tg)
        items = self.extra["tags"]
        return {"items": items[offset : offset + limit], "total": len(items)}

    async def close(self):
        pass


class Kv(FakeKv):
    async def aclose(self):
        pass


class Telegram:
    def __init__(self):
        self.msgs: dict[int, Msg] = {}
        self.new: list[Msg] = []
        self.toasts: list[str | None] = []
        self.menu: list[tuple[str, str]] = []
        self._ids = itertools.count(100)

    async def request(self, bot, method, timeout=None):
        await REAL_SLEEP(0)
        if isinstance(method, SendMessage):
            m = Msg(next(self._ids), method.text, method.reply_markup)
            self.msgs[m.id] = m
            self.new.append(m)
            return self._sent(bot, method.chat_id, m.id)
        if isinstance(method, EditMessageText):
            m = self.msgs.setdefault(method.message_id, Msg(method.message_id, ""))
            m.text, m.markup = method.text, method.reply_markup
            return self._sent(bot, method.chat_id, m.id)
        if isinstance(method, EditMessageReplyMarkup):
            self.msgs.setdefault(method.message_id, Msg(method.message_id, "")).markup = method.reply_markup
        if isinstance(method, AnswerCallbackQuery):
            self.toasts.append(method.text)
        if isinstance(method, SetMyCommands):
            self.menu = [(c.command, c.description) for c in method.commands]
        return True

    @staticmethod
    def _sent(bot, chat, message_id):
        return Message(message_id=message_id, date=DATE, chat=Chat(id=chat, type="private"), text="x").as_(bot)


class Harness:
    """One user's chat with the running bot; every action returns once the bot has nothing left to do."""

    def __init__(self, loop, tg: Telegram, api: AskApi, bot: Bot, uid: int):
        self.loop, self.tg, self.api, self.bot, self.uid = loop, tg, api, bot, uid
        self.dp = None
        self.main = None
        self.parked: set = set()
        self._ids = itertools.count(5000)

    async def _settle(self):
        deadline = REAL_MONOTONIC() + 15
        while True:
            await REAL_SLEEP(0)
            skip = {self.main, asyncio.current_task()} | self.parked
            if all(task.done() or task in skip for task in asyncio.all_tasks()):
                return
            assert REAL_MONOTONIC() < deadline, "the bot did not finish its work"

    def _feed(self, update: Update):
        async def go():
            await self.dp.feed_update(self.bot, update)
            await self._settle()

        self.loop.run_until_complete(go())

    def send(self, uid=None, **content) -> list[Msg]:
        uid, n, start = uid or self.uid, next(self._ids), len(self.tg.new)
        message = Message(message_id=n, date=DATE, chat=Chat(id=uid, type="private"),
                          from_user=User(id=uid, is_bot=False, first_name="u"), **content)
        self._feed(Update(update_id=n, message=message))
        return self.tg.new[start:]

    def say(self, text: str, uid=None) -> list[Msg]:
        return self.send(uid, text=text)

    def tap(self, on: int, label: str):
        found = [b for b in buttons(self._inline(on)) if b.text == label]
        assert found, f"no button {label!r} on message {on}: {self.rows(on)}"
        n, start, answered = next(self._ids), len(self.tg.new), len(self.tg.toasts)
        message = Message(message_id=on, date=DATE, chat=Chat(id=self.uid, type="private"),
                          from_user=User(id=1, is_bot=True, first_name="b"),
                          text=plain(self.tg.msgs[on].text) or "x", reply_markup=self._inline(on))
        query = CallbackQuery(id=str(n), chat_instance="c", message=message, data=found[0].callback_data,
                              from_user=User(id=self.uid, is_bot=False, first_name="u"))
        self._feed(Update(update_id=n, callback_query=query))
        toasts = self.tg.toasts[answered:]
        assert len(toasts) == 1, "a button press must be answered exactly once"
        return SimpleNamespace(toast=toasts[0], new=self.tg.new[start:])

    def clear_state(self):
        self.loop.run_until_complete(self.dp.fsm.get_context(self.bot, self.uid, self.uid).clear())

    def _inline(self, on: int):
        markup = self.tg.msgs[on].markup
        return markup if isinstance(markup, InlineKeyboardMarkup) else None

    def rows(self, on: int) -> list[list[str]]:
        return rows(self._inline(on))

    def labels(self, on: int) -> list[str]:
        return [label for row in self.rows(on) for label in row]

    def lines(self, on: int) -> list[str]:
        return lines(self.tg.msgs[on].text)

    def holding(self, line: str) -> list[Msg]:
        """Return the messages that now show this line."""
        return [m for m in self.tg.msgs.values() if line in lines(m.text)]

    def one(self, line: str) -> Msg:
        found = self.holding(line)
        assert len(found) == 1, f"{line!r} in {[plain(m.text) for m in self.tg.msgs.values()]}"
        return found[0]

    def waited(self) -> list[Msg]:
        """Return the messages that were sent as the waiting message."""
        return [m for m in self.tg.new if lines(m.sent) == WAITING]


@contextmanager
def harness(monkeypatch, *videos, uid=ALLOWED):
    from app.bot import main as bot_main
    from app.config import settings

    patch_settings(monkeypatch)
    monkeypatch.setattr(settings, "telegram_bot_token", "123456:ABCDEF")
    monkeypatch.setattr(settings, "api_key", "k")
    tg, api = Telegram(), AskApi(*videos, owner=uid)
    bot = Bot("123456:ABCDEF", default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.make_request = tg.request
    loop = asyncio.new_event_loop()
    h = Harness(loop, tg, api, bot, uid)
    started, stop = asyncio.Event(), asyncio.Event()

    class Dp(Dispatcher):
        def include_router(self, router):
            # The routers are module singletons, so detach them from the previous test's dispatcher.
            router._parent_router = None
            return super().include_router(router)

        async def start_polling(self, *a, **kw):
            h.dp = self
            started.set()
            await stop.wait()

    async def idle(*a, **kw):
        return None

    async def sleep(delay, result=None):
        if delay < PARKED_FROM:
            return await REAL_SLEEP(0, result)
        task = asyncio.current_task()
        h.parked.add(task)
        try:
            return await REAL_SLEEP(delay, result)
        finally:
            h.parked.discard(task)

    kv = Kv()
    monkeypatch.setattr(bot_main, "Bot", lambda *a, **kw: bot)
    monkeypatch.setattr(bot_main, "ApiClient", lambda *a, **kw: api)
    monkeypatch.setattr(bot_main, "Dispatcher", Dp)
    monkeypatch.setattr(bot_main, "RedisStorage", SimpleNamespace(from_url=lambda *a, **kw: MemoryStorage()))
    monkeypatch.setattr(bot_main, "Redis", SimpleNamespace(from_url=lambda *a, **kw: kv))
    monkeypatch.setattr(bot_main.events, "consume", idle)
    monkeypatch.setattr(bot_main.events, "sweep_loop", idle)
    monkeypatch.setattr(bot_main.deferred, "drain", idle)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    module = sys.modules.get("app.bot.ask")
    if module is not None and getattr(module, "sleep", None) is REAL_SLEEP:
        monkeypatch.setattr(module, "sleep", sleep)

    async def boot():
        h.main = loop.create_task(bot_main.main())
        while not started.is_set():
            if h.main.done():
                h.main.result()
            await REAL_SLEEP(0)

    try:
        loop.run_until_complete(boot())
        yield h
    finally:
        left = [t for t in asyncio.all_tasks(loop) if t is not h.main]
        for task in left:
            task.cancel()
        stop.set()
        if h.main is not None:
            left.append(h.main)
        if left:
            loop.run_until_complete(asyncio.gather(*left, return_exceptions=True))
        loop.close()
