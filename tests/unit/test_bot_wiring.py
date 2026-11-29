import asyncio
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, MessageEntity, Update, User
from bot_support import ALLOWED, STRANGER, make_video
from conftest import FakeStore

NOW = datetime.datetime(2025, 1, 1)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])
    monkeypatch.setattr(settings, "bot_edit_interval", 0)


def setup():
    from app.bot import callbacks, commands, handlers, modes
    from app.bot.access import AccessMiddleware

    calls = []
    bot = Bot("123456:ABCDEF")

    async def make_request(bot_, method, timeout=None):
        calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            return Message(message_id=500 + len(calls), date=NOW, chat=Chat(id=method.chat_id, type="private"), text="x")
        return True

    bot.session.make_request = make_request
    api = SimpleNamespace(
        list_videos=AsyncMock(return_value={"items": [], "total": 2}),
        post_link=AsyncMock(return_value={"id": 9, "status": "pending", "url": "u", "duplicate": False, "requeued": False}),
        get_video=AsyncMock(return_value=make_video(4, ai_tags=["a"], user_tags=[], retry_count=0)),
        patch_note=AsyncMock(return_value=make_video(4, ai_tags=[], user_tags=[], user_note="hi")),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.update.outer_middleware(AccessMiddleware())
    for r in (callbacks.router, modes.router, commands.router, handlers.router):
        # The routers are module singletons, so detach them from the previous test's dispatcher.
        r._parent_router = None
        dp.include_router(r)
    dp["api"], dp["store"] = api, FakeStore()
    return dp, bot, api, calls


def msg(text, uid=ALLOWED, mid=1, command=False):
    ents = [MessageEntity(type="bot_command", offset=0, length=len(text.split()[0]))] if command else None
    return Update(update_id=mid, message=Message(message_id=mid, date=NOW, chat=Chat(id=uid, type="private"),
                                                 from_user=User(id=uid, is_bot=False, first_name="u"), text=text, entities=ents))


def button(data, uid=ALLOWED, mid=2):
    m = Message(message_id=50, date=NOW, chat=Chat(id=uid, type="private"), from_user=User(id=1, is_bot=True, first_name="b"), text="card")
    return Update(update_id=mid, callback_query=CallbackQuery(id="1", chat_instance="c", from_user=User(id=uid, is_bot=False, first_name="u"),
                                                              message=m, data=data))


def feed(dp, bot, *updates):
    async def go():
        for u in updates:
            await dp.feed_update(bot, u)
        await asyncio.sleep(0)
        from app.bot import modes

        for t in list(modes._tasks):
            t.cancel()

    asyncio.run(go())


def sent_texts(calls):
    return [m.text for m in calls if isinstance(m, SendMessage)]


def test_stranger_gets_nothing_for_message_and_button():
    dp, bot, api, calls = setup()

    feed(dp, bot, msg("/start", STRANGER, command=True), button("m:mo:4:0", STRANGER))

    assert calls == [] and api.list_videos.await_count == 0


def test_start_sends_home_with_buttons():
    dp, bot, api, calls = setup()

    feed(dp, bot, msg("/start", command=True))

    (m,) = [c for c in calls if isinstance(c, SendMessage)]
    assert "Macalla" in m.text and "В архиве 2 записи" in m.text
    assert [b.text for b in m.reply_markup.inline_keyboard[0]] == ["Найти", "Как это работает"]


def test_button_press_is_parsed_edited_and_answered():
    dp, bot, api, calls = setup()

    feed(dp, bot, button("m:dl:4:0"))

    assert any(isinstance(c, EditMessageText) and "Удалить #4?" in c.text for c in calls)
    assert sum(isinstance(c, AnswerCallbackQuery) for c in calls) == 1


def test_note_flow_text_goes_to_the_note_not_to_link_intake():
    dp, bot, api, calls = setup()

    feed(dp, bot, button("m:nt:4:0"), msg("моя заметка", mid=3))

    api.patch_note.assert_awaited_once_with(ALLOWED, 4, "моя заметка")
    assert any(isinstance(c, EditMessageText) and c.text == "✅ Заметка сохранена для #4" for c in calls)
    assert api.post_link.await_count == 0


def test_without_a_mode_plain_text_gets_the_hint_and_a_link_is_posted():
    dp, bot, api, calls = setup()

    feed(dp, bot, msg("привет", mid=1), msg("https://vm.tiktok.com/abc/", mid=2))

    api.post_link.assert_awaited_once()
    assert any(isinstance(c, EditMessageText) and "Принято #9" in c.text for c in calls)


def test_link_only_message_in_note_mode_cancels_it_and_is_taken_as_a_new_video():
    dp, bot, api, calls = setup()

    feed(dp, bot, button("m:nt:4:0"), msg("https://vm.tiktok.com/abc/", mid=3))

    assert api.patch_note.await_count == 0 and api.post_link.await_count == 1
    assert any(isinstance(c, EditMessageText) and "вы прислали ссылку" in c.text for c in calls)


def test_command_in_a_mode_cancels_it_and_still_runs():
    dp, bot, api, calls = setup()

    feed(dp, bot, button("m:nt:4:0"), msg("/start", mid=3, command=True), msg("текст", mid=4))

    assert any("Macalla" in (t or "") for t in sent_texts(calls))
    assert api.patch_note.await_count == 0
    assert any(isinstance(c, EditMessageText) and c.text == "Заметка не сохранена: отменено." for c in calls)


def test_numbered_command_gets_its_dependencies_and_opens_the_screen():
    dp, bot, api, calls = setup()

    feed(dp, bot, msg("/tag 4", command=True))

    (m,) = [c for c in calls if isinstance(c, SendMessage)]
    assert "Теги #4" in m.text
    api.get_video.assert_awaited_once_with(ALLOWED, 4)
