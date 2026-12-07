"""Fake Telegram chat and API shared by the test_bot_ux_a_* files, plus the stored previous note and timeouts."""

import asyncio
import copy
import html
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from bot_support import ALLOWED, api_error, make_video
from conftest import FakeQueue, FakeStore

OTHER = 222
CARD = 50
VID = 4
TT = "https://vm.tiktok.com/"
DAY = 86400


def patch_settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED, OTHER])
    monkeypatch.setattr(settings, "bot_edit_interval", 0)
    monkeypatch.setattr(settings, "bot_note_timeout", 300)
    monkeypatch.setattr(settings, "bot_tag_timeout", 300)
    monkeypatch.setattr(settings, "bot_batch_threshold", 4)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def run(coro):
    """Run a coroutine and cancel the wait mode timers that belong to its event loop."""

    async def go():
        try:
            return await coro
        finally:
            from app.bot import modes

            for task in list(modes._tasks):
                task.cancel()

    return asyncio.run(go())


def plain(text) -> str:
    """Return the text as the user reads it."""
    return html.unescape(re.sub(r"<[^<>]+>", "", text or ""))


def lines(text) -> list[str]:
    return [line.strip() for line in plain(text).splitlines() if line.strip()]


def rows(markup) -> list[list[str]]:
    return [[b.text for b in row] for row in markup.inline_keyboard] if markup else []


def buttons(markup) -> list:
    return [b for row in markup.inline_keyboard for b in row] if markup else []


def utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def video(i=VID, **over):
    base = {"title": "Борщ", "ai_tags": ["борщ"], "user_tags": ["суп"], "retry_count": 0}
    return make_video(i, **{**base, **over})


def link(i, status="pending", duplicate=False, requeued=False):
    return {"id": i, "status": status, "url": "u", "duplicate": duplicate, "requeued": requeued}


class Msg:
    def __init__(self, id_, text, markup=None):
        self.id, self.text, self.markup = id_, text, markup
        # The text the message had when it was sent, before any edit.
        self.sent = text


class Chat:
    def __init__(self, uid):
        self.uid = uid
        self.msgs: dict[int, Msg] = {}
        self.new: list[Msg] = []
        self.edits: list[tuple[int, str]] = []
        # Each entry is (document, caption).
        self.docs: list[tuple] = []

    def add(self, text, markup=None):
        m = Msg(100 + len(self.new), text, markup)
        self.msgs[m.id] = m
        self.new.append(m)
        return SimpleNamespace(chat=SimpleNamespace(id=self.uid), message_id=m.id)

    async def answer(self, text=None, **kw):
        # Real sends yield to the event loop, which lets concurrent handlers interleave.
        await asyncio.sleep(0)
        return self.add(text if text is not None else kw.get("text"), kw.get("reply_markup"))

    async def answer_document(self, document, **kw):
        await asyncio.sleep(0)
        self.docs.append((document, kw.get("caption")))
        return self.add(kw.get("caption") or "", kw.get("reply_markup"))


class Bot:
    def __init__(self, chat: Chat):
        self.chat = chat
        self.edit_error: Exception | None = None

    async def edit_message_text(self, **kw):
        await asyncio.sleep(0)
        if self.edit_error:
            raise self.edit_error
        m = self.chat.msgs.setdefault(kw["message_id"], Msg(kw["message_id"], ""))
        # Telegram drops the inline keyboard when an edit brings none.
        m.text, m.markup = kw["text"], kw.get("reply_markup")
        self.chat.edits.append((m.id, m.text))

    async def edit_message_reply_markup(self, **kw):
        await asyncio.sleep(0)
        m = self.chat.msgs.setdefault(kw["message_id"], Msg(kw["message_id"], ""))
        m.markup = kw.get("reply_markup")

    async def send_message(self, *args, **kw):
        await asyncio.sleep(0)
        chat_id, text = (list(args) + [None, None])[:2]
        return self.chat.add(kw.get("text", text), kw.get("reply_markup"))


class Api(FakeQueue):
    """Fake API that keeps videos per owner; errors[name] raises and before[name] is awaited first."""

    def __init__(self, *videos, owner=ALLOWED):
        self.videos = {v["id"]: v for v in videos}
        self.owner = {i: owner for i in self.videos}
        self.errors: dict[str, Exception] = {}
        self.before: dict = {}
        self.links: list = []
        # Calls are recorded as (name, telegram_id, *arguments).
        self.calls: list[tuple] = []

    def names(self, name):
        return [c for c in self.calls if c[0] == name]

    async def _call(self, name, tg, *args):
        self.calls.append((name, tg, *args))
        await asyncio.sleep(0)
        if name in self.before:
            await self.before[name]()
        if name in self.errors:
            raise self.errors[name]

    def _own(self, tg, vid):
        if vid not in self.videos or self.owner[vid] != tg:
            raise api_error("not_found", 404)
        return self.videos[vid]

    def _page(self, tg, items, limit, offset):
        items = [copy.deepcopy(v) for v in items if self.owner[v["id"]] == tg]
        return {"items": items[offset : offset + limit], "total": len(items)}

    async def get_settings(self, tg):
        return {"language": "ru", "summary_language": "ru"}

    async def patch_settings(self, tg, **fields):
        return {"language": "ru", "summary_language": "ru", **fields}

    async def get_video(self, tg, vid):
        await self._call("get_video", tg, vid)
        return copy.deepcopy(self._own(tg, vid))

    async def post_link(self, tg, url):
        await self._call("post_link", tg, url)
        result = self.links.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def patch_tags(self, tg, vid, add, remove):
        from app.shared.tags import MAX_TAG_LEN, MAX_TAGS_PER_VIDEO, normalize_tags

        await self._call("patch_tags", tg, vid, list(add), list(remove))
        v = self._own(tg, vid)
        add, remove = normalize_tags(list(add)), normalize_tags(list(remove))
        after = set(v["ai_tags"] + v["user_tags"] + add) - set(remove)
        if len(after) > MAX_TAGS_PER_VIDEO or any(len(x) > MAX_TAG_LEN for x in add):
            raise api_error("invalid_tags")
        v["user_tags"] = [x for x in dict.fromkeys(v["user_tags"] + add) if x not in remove]
        v["ai_tags"] = [x for x in v["ai_tags"] if x not in remove]
        return copy.deepcopy(v)

    async def patch_note(self, tg, vid, note):
        from app.shared.schemas import NOTE_MAX

        await self._call("patch_note", tg, vid, note)
        v = self._own(tg, vid)
        if note is not None and len(note) > NOTE_MAX:
            raise api_error("invalid_request")
        v["user_note"] = note
        return copy.deepcopy(v)

    async def delete_video(self, tg, vid):
        await self._call("delete_video", tg, vid)
        self._own(tg, vid)
        del self.videos[vid]

    async def retry_video(self, tg, vid):
        await self._call("retry_video", tg, vid)
        v = self._own(tg, vid)
        if v["status"] != "error" or v["error_reason"] in ("too_long", "too_large"):
            raise api_error("not_retryable", 409)
        if v["retry_count"] >= 3:
            raise api_error("retry_limit", 409)
        v.update(status="pending", error_reason=None, retry_count=v["retry_count"] + 1)
        return copy.deepcopy(v)

    async def list_videos(self, tg, limit=10, offset=0, **kw):
        await self._call("list_videos", tg)
        return self._page(tg, self.videos.values(), limit, offset)

    async def search(self, tg, q, limit=10, offset=0, **kw):
        await self._call("search", tg, q)
        found = [v for v in self.videos.values() if q.casefold() in (v.get("title") or "").casefold()]
        return self._page(tg, found, limit, offset)

    async def mark_notified(self, tg, vid):
        await self._call("mark_notified", tg, vid)


class World:
    """One user's chat with the bot; text and commands are routed the way the routers do it."""

    def __init__(self, *videos, uid=ALLOWED, storage=None):
        self.uid = uid
        self.chat = Chat(uid)
        self.bot = Bot(self.chat)
        self.api = Api(*videos, owner=uid)
        self.store = FakeStore()
        self.state = FSMContext(storage or MemoryStorage(), StorageKey(1, uid, uid))
        self.chat.msgs[CARD] = Msg(CARD, "card")

    def message(self, text):
        return SimpleNamespace(
            text=text, entities=None, caption=None, caption_entities=None, message_id=1,
            from_user=SimpleNamespace(id=self.uid), chat=SimpleNamespace(type="private", id=self.uid),
            answer=self.chat.answer, reply=self.chat.answer, answer_document=self.chat.answer_document,
        )

    async def apress(self, a, v=VID, i=0, on=CARD):
        from app.bot import callbacks, ui

        shown = self.chat.msgs.setdefault(on, Msg(on, "old"))
        msg = SimpleNamespace(
            chat=SimpleNamespace(type="private", id=self.uid), message_id=on, reply_markup=shown.markup,
            text=plain(shown.text), html_text=shown.text,
            answer=self.chat.answer, answer_document=self.chat.answer_document,
        )
        query = SimpleNamespace(from_user=SimpleNamespace(id=self.uid), message=msg, answer=AsyncMock())
        start = len(self.chat.new)
        await callbacks.on_callback(query, ui.Cb(a=a, v=v, i=i), self.api, self.bot, self.state, self.store)
        assert query.answer.await_count == 1, "a button press must be answered exactly once"
        call = query.answer.await_args
        toast = call.args[0] if call.args else call.kwargs.get("text")
        return SimpleNamespace(toast=toast, new=self.chat.new[start:])

    def press(self, a, v=VID, i=0, on=CARD):
        return run(self.apress(a, v, i, on))

    def button(self, on, label):
        found = [b for b in buttons(self.chat.msgs[on].markup) if b.text == label]
        assert found, f"no button {label!r} on message {on}: {rows(self.chat.msgs[on].markup)}"
        return found[0]

    def data(self, on, label):
        from app.bot import ui

        return ui.Cb.unpack(self.button(on, label).callback_data)

    def tap(self, on, label):
        cb = self.data(on, label)
        return self.press(cb.a, cb.v, cb.i, on=on)

    async def asay(self, text):
        from app.bot import handlers, modes

        message, start = self.message(text), len(self.chat.new)
        if await self.state.get_state() is not None:
            try:
                await modes.on_mode_text(message, self.api, self.bot, self.state, self.store)
                return self.chat.new[start:]
            except SkipHandler:
                pass
        await handlers.on_text(message, self.api, self.bot, self.store, self.state)
        return self.chat.new[start:]

    def say(self, text):
        return run(self.asay(text))

    async def acommand(self, name, args=None):
        from app.bot import commands, modes

        message, start = self.message(f"/{name} {args or ''}".strip()), len(self.chat.new)
        if await self.state.get_state() is not None:
            try:
                await modes.on_command_in_mode(message, self.bot, self.state)
            except SkipHandler:
                pass
        command = SimpleNamespace(args=args)
        if name == "archive":
            await commands.on_archive(message, self.api, self.bot, self.state)
        elif name == "search":
            await commands.on_search(message, command, self.api, self.bot, self.state)
        else:
            handler = getattr(commands, f"on_{name}")
            await handler(message, command, self.api, self.bot, self.state, self.store)
        return self.chat.new[start:]

    def command(self, name, args=None):
        return run(self.acommand(name, args))

    def text(self, on=CARD) -> str:
        return plain(self.chat.msgs[on].text)

    def rows(self, on=CARD):
        return rows(self.chat.msgs[on].markup)

    def mode(self) -> dict | None:
        async def go():
            if await self.state.get_state() is None:
                return None
            return (await self.state.get_data()).get("mode")

        return run(go())

    def set_deadline(self, deadline: float):
        async def go():
            mode = (await self.state.get_data())["mode"]
            await self.state.update_data(mode={**mode, "deadline": deadline})

        run(go())


def with_label(messages, label) -> Msg:
    found = [m for m in messages if label in [b.text for b in buttons(m.markup)]]
    assert len(found) == 1, [(m.text, rows(m.markup)) for m in messages]
    return found[0]


class FakeKv:
    """The async Redis calls the bot store may use, with decode_responses=True and recorded TTLs."""

    def __init__(self):
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    async def set(self, name, value, ex=None, **kw):
        self.data[name] = value.decode() if isinstance(value, bytes) else str(value)
        if ex is not None:
            self.ttl[name] = int(ex.total_seconds()) if isinstance(ex, timedelta) else int(ex)
        elif not kw.get("keepttl"):
            self.ttl.pop(name, None)
        return True

    async def setex(self, name, time, value):
        return await self.set(name, value, ex=time)

    async def get(self, name):
        return self.data.get(name)

    async def exists(self, *names):
        return sum(n in self.data for n in names)

    async def delete(self, *names):
        return sum(self.data.pop(n, None) is not None for n in names)

    async def incr(self, name, amount=1):
        self.data[name] = str(int(self.data.get(name, 0)) + amount)
        return int(self.data[name])

    async def expire(self, name, time, **kw):
        self.ttl[name] = int(time.total_seconds()) if isinstance(time, timedelta) else int(time)
        return True


def real_store():
    from app.bot.store import Store

    kv = FakeKv()
    return Store(kv), kv


def test_store_get_prev_note_without_entry_returns_none():
    store, _ = real_store()

    assert run(store.get_prev_note(ALLOWED, VID)) is None


@pytest.mark.parametrize("note", ["old note", "", None, 'two\nlines: "quoted" | {braces}'])
def test_store_set_prev_note_then_get_returns_note_and_returned_version(note):
    store, _ = real_store()

    ver = run(store.set_prev_note(ALLOWED, VID, note))

    assert isinstance(ver, int)
    assert run(store.get_prev_note(ALLOWED, VID)) == {"note": note, "ver": ver}


def test_store_set_prev_note_again_replaces_note_under_a_new_version():
    store, _ = real_store()

    first = run(store.set_prev_note(ALLOWED, VID, "one"))
    second = run(store.set_prev_note(ALLOWED, VID, "two"))

    assert second != first
    assert run(store.get_prev_note(ALLOWED, VID)) == {"note": "two", "ver": second}


@pytest.mark.parametrize("tg,vid", [(OTHER, VID), (ALLOWED, VID + 1)], ids=["other_user", "other_video"])
def test_store_prev_note_is_separate_per_user_and_video(tg, vid):
    store, _ = real_store()
    run(store.set_prev_note(ALLOWED, VID, "mine"))

    assert run(store.get_prev_note(tg, vid)) is None


def test_store_prev_note_is_kept_for_24_hours():
    store, kv = real_store()

    run(store.set_prev_note(ALLOWED, VID, "marker-note"))

    holders = [k for k, v in kv.data.items() if "marker-note" in v]
    assert holders and all(kv.ttl.get(k) == DAY for k in holders)


@pytest.mark.parametrize("name", ["bot_note_timeout", "bot_tag_timeout"])
def test_settings_input_timeout_defaults_to_five_minutes(name):
    from app.config import Settings

    assert Settings.model_fields[name].default == 300


def test_modes_skip_window_is_five_seconds():
    from app.bot import modes

    assert modes.SKIP_SECONDS == 5
