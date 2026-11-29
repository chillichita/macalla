"""The command menu, the help text, the removed /list and unknown commands."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bot_support import ALLOWED, STRANGER

from unit.test_bot_ux_a_base import TT, link, patch_settings, run, video
from unit.test_bot_ux_b_base import B
from unit.test_bot_ux_b_screens import (
    assert_bottom_keyboard,
    dispatcher,
    edits,
    menu_of,
    sent,
)
from unit.test_bot_wiring import button, feed, msg

UNKNOWN = "❗ Такой команды нет. Все команды: /help"
MENU = [
    ("start", "Главный экран"),
    ("search", "Найти видео"),
    ("archive", "Все видео"),
    ("errors", "Что не обработалось"),
    ("note", "Заметка к видео"),
    ("tag", "Теги видео"),
    ("delete", "Удалить видео"),
    ("retry", "Повторить обработку"),
    ("help", "Как пользоваться"),
]
HELP = "\n".join([
    "<b>Команды</b>",
    "/start — приветствие и что умеет бот",
    "/search — открыть поиск",
    "/search борщ — сразу искать «борщ»",
    "/archive — все видео",
    "/errors — видео, которые не обработались",
    "/help — этот список",
    "",
    "<b>Команды с номером видео</b> (номер виден на карточке: #30)",
    "/note 30 — заметка: посмотреть, дописать, заменить, стереть",
    "/tag 30 — теги: добавить, убрать",
    "/delete 30 — удалить, сначала спрошу подтверждение",
    "/retry 30 — обработать ещё раз после ошибки",
    "",
    "Без номера /note, /tag и /delete открывают архив для выбора видео, а /retry открывает список ошибок.",
    "Чтобы сохранить видео, команда не нужна: просто пришлите ссылку.",
])


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    from app.config import settings

    patch_settings(monkeypatch)
    monkeypatch.setattr(settings, "bot_search_timeout", 60)


def test_set_menu_registers_all_commands_in_order():
    from app.bot import main

    bot = SimpleNamespace(set_my_commands=AsyncMock())

    asyncio.run(main.set_menu(bot))

    bot.set_my_commands.assert_awaited_once()
    assert menu_of(bot.set_my_commands) == MENU


def test_help_does_not_mention_the_removed_list_command():
    from app.bot import handlers

    w = B()

    run(handlers.on_help(w.message("/help")))

    (m,) = w.chat.new
    assert m.sent == HELP


@pytest.mark.parametrize("text", ["/foo", "/list", "/list 4", "/x 30", "/", "/борщ"])
def test_unknown_command_is_refused_with_the_bottom_keyboard(text):
    w = B(video())

    new = w.say(text)

    (m,) = new
    assert m.sent == UNKNOWN
    assert_bottom_keyboard(m.markup)
    assert w.api.calls == []


@pytest.mark.parametrize("text", ["что такое /foo", "борщ 1/2"])
def test_text_with_a_slash_inside_still_gets_the_help(text):
    w = B()

    (m,) = w.say(text)

    assert m.sent == HELP


def test_unknown_command_with_a_tiktok_link_takes_the_link():
    w = B()
    w.api.links = [link(13)]

    new = w.say(f"/foo {TT}abc/")

    assert w.api.names("post_link") == [("post_link", ALLOWED, TT + "abc/")]
    assert all(m.sent != UNKNOWN for m in new)


def test_unknown_command_with_another_platforms_link_answers_about_the_link():
    w = B()

    new = w.say("/foo https://youtu.be/abc")

    assert new and all(m.sent != UNKNOWN for m in new)
    assert "поддерж" in new[-1].text.lower()


def test_unknown_command_from_a_stranger_is_silent():
    from app.bot import handlers

    w = B()
    message = w.message("/foo")
    message.from_user.id = message.chat.id = STRANGER

    run(handlers.on_text(message, w.api, w.bot, w.store, w.state))

    assert w.chat.new == [] and w.api.calls == []


@pytest.mark.parametrize("text", ["/list", "/foo"])
def test_unknown_command_through_the_dispatcher_opens_nothing(text):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg(text, command=True))

    (m,) = sent(calls)
    assert m.text == UNKNOWN and edits(calls) == []
    assert_bottom_keyboard(m.reply_markup)
    assert api.list_videos.await_count == 0 and api.post_link.await_count == 0


@pytest.mark.parametrize("command", ["/list", "/foo"])
@pytest.mark.parametrize(
    "opener,cancelled,write",
    [
        ("m:nt:4:0", "Заметка не сохранена: отменено.", "patch_note"),
        ("m:ta:4:0", "Тег не добавлен: отменено.", "patch_tags"),
    ],
    ids=["note", "tag"],
)
def test_unknown_command_during_input_cancels_it(opener, cancelled, write, command):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(opener), msg(command, mid=3, command=True), msg("уже не ввод", mid=4))

    assert any(c.text == cancelled for c in edits(calls))
    assert getattr(api, write).await_count == 0
    assert UNKNOWN in [m.text for m in sent(calls)]


def test_unknown_command_in_search_mode_ends_the_search():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg("Найти", mid=1), msg("/foo", mid=2, command=True), msg("борщ", mid=3))

    assert api.search.await_count == 0
    assert UNKNOWN in [m.text for m in sent(calls)]
