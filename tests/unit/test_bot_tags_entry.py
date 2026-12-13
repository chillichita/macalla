"""Ways into the tag screen: the bottom button, /tags, the menu, /start and /help; the old Find button."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import ReplyKeyboardMarkup
from aiohttp import web
from bot_support import ALLOWED, STRANGER, make_video

from unit.test_bot_api_client import _error_of
from unit.test_bot_api_client import _run as call_client
from unit.test_bot_ux_a_base import patch_settings, run, video
from unit.test_bot_ux_b_base import B
from unit.test_bot_wiring import button, feed, msg, setup

SEARCHING = "⏳ Ищу…"
KEYBOARD = [["Архив", "По тегам"]]
PLACEHOLDER = "Ссылка TikTok, Instagram или слово для поиска"
NOTE_CANCELLED = "Заметка не сохранена: отменено."
TAG_CANCELLED = "Тег не добавлен: отменено."
FIND = "\n".join([
    "<b>Найти</b>",
    "Что ищем? Напишите слово.",
    "<i>Ищу по названию, автору, резюме, тексту видео, тегам и заметкам</i>",
])
HELP = "\n".join([
    "<b>Команды</b>",
    "/start — приветствие и что умеет бот",
    "/search — открыть поиск",
    "/search борщ — сразу искать «борщ»",
    "/ask вопрос — отвечу на вопрос по вашим резюме и заметкам и назову номера видео (поиск только находит видео)",
    "/archive — все видео",
    "/errors — видео, которые не обработались",
    "/tags — видео по тегам",
    "/language — язык бота и новых резюме",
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
    "Чтобы найти видео, тоже: напишите слово или несколько слов.",
    "Голосовое до 30 секунд: «найди …» ищет, «спроси …» задаёт вопрос по архиву.",
])
MENU = [
    ("start", "Главный экран"),
    ("search", "Найти видео"),
    ("ask", "Спросить архив"),
    ("archive", "Все видео"),
    ("tags", "Видео по тегам"),
    ("errors", "Что не обработалось"),
    ("note", "Заметка к видео"),
    ("tag", "Теги видео"),
    ("delete", "Удалить видео"),
    ("retry", "Повторить обработку"),
    ("language", "Язык"),
    ("help", "Как пользоваться"),
]
OPENERS = [("n:nt:4:0", NOTE_CANCELLED, "patch_note"), ("n:ta:4:0", TAG_CANCELLED, "patch_tags")]
TAG_ENTRIES = [("По тегам", False), ("/tags", True)]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def start_text(count_line: str) -> str:
    from app.bot.links import MAX_LINKS

    return "\n".join([
        "<b>Macalla</b>",
        "Привет! Я сохраняю видео TikTok и Instagram в ваш личный архив: распознаю речь, пишу резюме и ставлю теги, "
        "чтобы видео было легко найти.",
        "",
        f"Пришлите ссылку, можно до {MAX_LINKS} в одном сообщении.",
        "",
        "Кнопки под полем ввода:",
        "«Архив» (/archive) — все ваши видео",
        "«По тегам» (/tags) — видео по темам",
        "Чтобы найти видео, просто напишите слово (или /search).",
        "/ask — задать вопрос по архиву",
        "",
        "/errors — что не обработалось",
        "/help — все команды",
        "",
        count_line,
    ])


def assert_new_keyboard(markup):
    assert isinstance(markup, ReplyKeyboardMarkup), markup
    assert [[b.text for b in row] for row in markup.keyboard] == KEYBOARD
    assert markup.is_persistent is True and markup.resize_keyboard is True
    assert markup.input_field_placeholder == PLACEHOLDER


def dispatcher():
    dp, bot, api, calls = setup()
    api.list_tags = AsyncMock(return_value={"items": [{"name": "суп", "count": 4}], "total": 1})
    api.search = AsyncMock(return_value={"items": [], "total": 0})
    api.patch_tags = AsyncMock(return_value=make_video(4, ai_tags=["a"], user_tags=[], retry_count=0))
    return dp, bot, api, calls


def sent(calls) -> list:
    return [c for c in calls if isinstance(c, SendMessage)]


def edits(calls) -> list:
    return [c for c in calls if isinstance(c, EditMessageText)]


@pytest.mark.parametrize("videos,count", [([video()], "В архиве 1 видео"), ([], "Архив пока пуст")])
def test_start_describes_the_new_bottom_buttons_and_sends_them(videos, count):
    from app.bot import handlers

    w = B(*videos)

    run(handlers.on_start(w.message("/start"), w.api, w.state))

    (m,) = w.chat.new
    assert m.sent == start_text(f"<i>{count}</i>")
    assert_new_keyboard(m.markup)


def test_help_lists_the_tags_command_after_errors_with_the_new_keyboard():
    from app.bot import handlers

    w = B()

    run(handlers.on_help(w.message("/help")))

    (m,) = w.chat.new
    assert m.sent == HELP
    assert_new_keyboard(m.markup)


def test_set_menu_registers_tags_after_archive():
    from app.bot import main

    bot = SimpleNamespace(set_my_commands=AsyncMock())

    asyncio.run(main.set_menu(bot))

    bot.set_my_commands.assert_awaited_once()
    call = bot.set_my_commands.await_args
    commands = call.args[0] if call.args else call.kwargs["commands"]
    assert [(c.command, c.description) for c in commands] == MENU


@pytest.mark.parametrize("text,command", TAG_ENTRIES)
def test_tags_button_and_command_open_the_tag_screen(text, command):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg(text, command=command))

    assert [m.text for m in sent(calls)] == [SEARCHING]
    (shown,) = edits(calls)
    assert shown.text.startswith("<b>Теги: 1</b>\nНажмите тег, чтобы увидеть видео.")
    assert [[b.text for b in row] for row in shown.reply_markup.inline_keyboard] == [["#суп (4)"]]
    assert api.list_tags.await_args.args[0] == ALLOWED
    assert api.search.await_count == 0 and api.post_link.await_count == 0


@pytest.mark.parametrize("text,command", TAG_ENTRIES)
def test_tags_button_and_command_from_a_stranger_are_silent(text, command):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg(text, STRANGER, command=command))

    assert calls == [] and api.list_tags.await_count == 0


def test_tag_screen_button_press_is_handled_through_the_dispatcher():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button("n:tl:0:0"))

    (shown,) = edits(calls)
    assert shown.text.startswith("<b>Теги: 1</b>")
    assert api.list_tags.await_args.args[0] == ALLOWED


@pytest.mark.parametrize("text,command", TAG_ENTRIES)
@pytest.mark.parametrize("opener,cancelled,write", OPENERS, ids=["note", "tag"])
def test_tags_button_or_command_during_input_cancels_it_and_is_not_saved(opener, cancelled, write, text, command):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(opener), msg(text, mid=3, command=command), msg("уже не ввод", mid=4))

    assert any(c.text == cancelled for c in edits(calls))
    assert getattr(api, write).await_count == 0
    assert api.list_tags.await_count == 1


@pytest.mark.parametrize("text", ["по тегам", "По тегам борщ"])
def test_text_similar_to_the_tags_button_is_saved_as_a_note(text):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button("n:nt:4:0"), msg(text, mid=3))

    api.patch_note.assert_awaited_once_with(ALLOWED, 4, text)
    assert api.list_tags.await_count == 0


@pytest.mark.parametrize("text", ["по тегам", "По тегам борщ"])
def test_text_similar_to_the_tags_button_is_searched(text):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg(text))

    assert api.search.await_args.args[:2] == (ALLOWED, text)
    assert api.list_tags.await_count == 0


@pytest.mark.parametrize("text,command", [("Найти", False), ("/search", True)])
def test_old_find_button_and_search_command_answer_with_the_new_keyboard(text, command):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg(text, command=command))

    (screen,) = sent(calls)
    assert screen.text == FIND
    assert_new_keyboard(screen.reply_markup)
    assert api.search.await_count == 0 and api.list_tags.await_count == 0


@pytest.mark.parametrize("opener,cancelled,write", OPENERS, ids=["note", "tag"])
def test_old_find_button_during_input_cancels_it_and_sends_the_new_keyboard(opener, cancelled, write):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(opener), msg("Найти", mid=3))

    assert any(c.text == cancelled for c in edits(calls))
    assert getattr(api, write).await_count == 0
    (screen,) = [c for c in sent(calls) if c.text == FIND]
    assert_new_keyboard(screen.reply_markup)


def tags_request(*args, **kw) -> tuple[dict, dict]:
    seen = {}
    body = {"items": [{"name": "суп", "count": 4}], "total": 1}

    async def handler(request):
        seen.update(
            method=request.method, path=request.path, query=dict(request.query),
            tg=request.headers.get("X-Telegram-Id"),
        )
        return web.json_response(body)

    result = call_client(handler, lambda c: c.list_tags(*args, **kw))
    assert result == body
    return seen, seen.get("query", {})


def test_api_client_list_tags_gets_the_tags_of_the_user():
    seen, query = tags_request(321, 10, 20)

    assert (seen["method"], seen["path"], seen["tg"]) == ("GET", "/api/tags", "321")
    assert query == {"limit": "10", "offset": "20"}


def test_api_client_list_tags_defaults_to_the_first_ten():
    _, query = tags_request(321)

    assert query.get("limit", "10") == "10" and query.get("offset", "0") == "0"
    assert set(query) <= {"limit", "offset"}


def test_api_client_list_tags_server_error_raises_bot_api_error():
    async def handler(request):
        return web.json_response({"detail": {"code": "internal_error"}}, status=500)

    err = _error_of(handler, lambda c: c.list_tags(321))

    assert err.status == 500
