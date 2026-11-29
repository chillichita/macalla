"""Reply keyboard, /start, /help, the Find screen and the old home buttons."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.methods import EditMessageReplyMarkup, EditMessageText, SendMessage
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)
from bot_support import ALLOWED, api_error, make_video

from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    TT,
    VID,
    Msg,
    lines,
    link,
    patch_settings,
    run,
    video,
)
from unit.test_bot_ux_b_base import ALL, B
from unit.test_bot_wiring import button, feed, msg, setup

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
FIND = "\n".join([
    "<b>Найти</b>",
    "Что ищем? Напишите слово.",
    "<i>Ищу по названию, резюме, тексту видео, тегам и заметкам</i>",
])
CANCELLED = "Поиск отменён"
NOTE_CANCELLED = "Заметка не сохранена: отменено."


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    from app.config import settings

    patch_settings(monkeypatch)
    monkeypatch.setattr(settings, "bot_search_timeout", 60)


def start_text(count_line: str) -> str:
    from app.bot.links import MAX_LINKS

    return "\n".join([
        "<b>Macalla</b>",
        "Привет! Я сохраняю видео TikTok в ваш личный архив: распознаю речь, пишу резюме и ставлю теги, "
        "чтобы видео было легко найти.",
        "",
        f"Пришлите ссылку, можно до {MAX_LINKS} в одном сообщении.",
        "",
        "Кнопки под полем ввода:",
        "«Архив» (/archive) — все ваши видео",
        "«Найти» (/search) — поиск по слову",
        "",
        "/errors — что не обработалось",
        "/help — все команды",
        "",
        count_line,
    ])


def assert_bottom_keyboard(markup):
    assert isinstance(markup, ReplyKeyboardMarkup), markup
    assert [[b.text for b in row] for row in markup.keyboard] == [["Архив", "Найти"]]
    assert markup.is_persistent is True and markup.resize_keyboard is True


def start(w: B):
    from app.bot import handlers

    run(handlers.on_start(w.message("/start"), w.api, w.state))
    (m,) = w.chat.new
    return m


@pytest.mark.parametrize("total", [1, 5, 21])
def test_start_with_videos_sends_the_exact_greeting_with_the_count(total):
    w = B(*[video(i) for i in range(1, total + 1)])

    m = start(w)

    assert m.sent == start_text(f"<i>В архиве {total} видео</i>")


def test_start_with_an_empty_archive_says_it_is_empty():
    m = start(B())

    assert m.sent == start_text("<i>Архив пока пуст</i>")


def test_start_during_an_api_outage_says_the_archive_is_empty():
    w = B(video())
    w.api.errors["list_videos"] = api_error("api_unavailable", 0)

    m = start(w)

    assert m.sent == start_text("<i>Архив пока пуст</i>")
    assert_bottom_keyboard(m.markup)


def test_start_sends_the_bottom_keyboard():
    m = start(B(video()))

    assert_bottom_keyboard(m.markup)


def test_start_counts_only_the_current_users_videos():
    w = B(video(), uid=OTHER)

    start(w)

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}


def test_help_sends_the_exact_command_list_with_the_bottom_keyboard():
    from app.bot import handlers

    w = B()

    run(handlers.on_help(w.message("/help")))

    (m,) = w.chat.new
    assert m.sent == HELP
    assert_bottom_keyboard(m.markup)


@pytest.mark.parametrize("text", ["привет", "спасибо", "архив", "найти", "Архив рецептов", "Найти борщ"])
def test_text_without_a_link_gets_the_command_list_with_the_bottom_keyboard(text):
    w = B(video())

    new = w.say(text)

    (m,) = new
    assert m.sent == HELP
    assert_bottom_keyboard(m.markup)
    assert w.api.calls == []


def dispatcher():
    dp, bot, api, calls = setup()
    api.list_videos = AsyncMock(return_value={"items": [make_video(4, title="Борщ", retry_count=0)], "total": 1})
    api.search = AsyncMock(return_value={"items": [], "total": 0})
    api.patch_tags = AsyncMock(return_value=make_video(4, ai_tags=["a"], user_tags=[], retry_count=0))
    return dp, bot, api, calls


def sent(calls) -> list:
    return [c for c in calls if isinstance(c, SendMessage)]


def edits(calls) -> list:
    return [c for c in calls if isinstance(c, EditMessageText)]


def inline(markup) -> list[list[str]]:
    return [[b.text for b in row] for row in markup.inline_keyboard] if markup else []


def message_id_of(calls, method) -> int:
    # The fake session numbers a sent message by its position among the calls.
    return 500 + calls.index(method) + 1


@pytest.mark.parametrize("text,command", [("Архив", False), ("/archive", True)])
def test_archive_button_and_commands_open_the_archive(text, command):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg(text, command=command))

    assert [m.text for m in sent(calls)] == ["⏳ Ищу…"]
    (shown,) = edits(calls)
    assert lines(shown.text)[0] == "Архив: 1" and inline(shown.reply_markup)[0] == ALL
    assert api.list_videos.await_args.args[0] == ALLOWED
    assert api.post_link.await_count == 0


def test_errors_command_is_routed_to_the_errors_list():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg("/errors", command=True))

    api.list_videos.assert_awaited_once()
    call = api.list_videos.await_args
    assert call.args[0] == ALLOWED and "error" in (*call.args, *call.kwargs.values())
    assert [m.text for m in sent(calls)] == ["⏳ Ищу…"]


def test_errors_command_during_input_cancels_it():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button("m:nt:4:0"), msg("/errors", mid=3, command=True), msg("уже не ввод", mid=4))

    assert any(c.text == NOTE_CANCELLED for c in edits(calls))
    assert api.patch_note.await_count == 0 and api.list_videos.await_count == 1


def test_find_button_opens_the_find_screen_with_a_cancel_button():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg("Найти"))

    (screen,) = sent(calls)
    assert screen.text == FIND
    assert inline(screen.reply_markup) == [["Отмена"]]
    assert screen.reply_markup.inline_keyboard[0][0].callback_data == "m:cx:0:2"
    assert api.search.await_count == 0


def test_word_after_the_find_button_is_searched():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg("Найти", mid=1), msg("борщ", mid=2))

    assert api.search.await_args.args[:2] == (ALLOWED, "борщ")


@pytest.mark.parametrize("pressed", ["Архив", "Найти"])
@pytest.mark.parametrize(
    "opener,cancelled,write",
    [("m:nt:4:0", NOTE_CANCELLED, "patch_note"), ("m:ta:4:0", "Тег не добавлен: отменено.", "patch_tags")],
    ids=["note", "tag"],
)
def test_bottom_button_during_input_cancels_it_and_is_not_saved(pressed, opener, cancelled, write):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(opener), msg(pressed, mid=3), msg("уже не ввод", mid=4))

    assert any(c.text == cancelled for c in edits(calls))
    assert getattr(api, write).await_count == 0


@pytest.mark.parametrize("pressed", ["Архив", "Найти"])
def test_bottom_button_during_input_still_opens_its_screen(pressed):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button("m:nt:4:0"), msg(pressed, mid=3))

    if pressed == "Архив":
        assert api.list_videos.await_count == 1
    else:
        assert FIND in [m.text for m in sent(calls)]


@pytest.mark.parametrize("text", ["архив", "найти", "Архив рецептов"])
def test_text_similar_to_a_bottom_button_is_saved_as_a_note(text):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button("m:nt:4:0"), msg(text, mid=3))

    api.patch_note.assert_awaited_once_with(ALLOWED, 4, text)
    assert api.list_videos.await_count == 0


def test_archive_button_in_search_mode_is_not_a_query_and_removes_the_cancel_button():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg("Найти", mid=1), msg("Архив", mid=2))

    screen = message_id_of(calls, sent(calls)[0])
    assert api.search.await_count == 0 and api.list_videos.await_count == 1
    removed = [c for c in calls if isinstance(c, (EditMessageText, EditMessageReplyMarkup)) and c.message_id == screen]
    assert removed and not removed[-1].reply_markup
    assert all(c.text == FIND for c in removed if isinstance(c, EditMessageText))


def test_find_button_in_search_mode_is_not_a_query():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, msg("Найти", mid=1), msg("Найти", mid=2))

    assert api.search.await_count == 0
    assert [m.text for m in sent(calls)] == [FIND, FIND]


def find_screen(*videos):
    w = B(*(videos or [video()]))
    (screen,) = w.command("search")
    return w, screen


def test_search_command_without_a_word_shows_the_exact_find_screen():
    w, screen = find_screen()

    assert screen.sent == FIND
    assert w.rows(screen.id) == [["Отмена"]]
    assert w.mode()["kind"] == "search" and w.api.calls == []


def test_find_cancel_button_says_cancelled_and_removes_the_buttons():
    w, screen = find_screen()

    w.tap(screen.id, "Отмена")

    assert w.chat.msgs[screen.id].text == CANCELLED and w.rows(screen.id) == []
    assert w.mode() is None


def test_text_after_find_cancel_is_not_searched():
    w, screen = find_screen()
    w.tap(screen.id, "Отмена")

    w.say("борщ")

    assert w.api.searched == []


def test_find_cancel_without_a_search_mode_gives_the_same_text():
    w = B()

    w.press("cx", v=0, i=2)

    assert w.text() == CANCELLED and w.rows() == []


def test_find_cancel_after_the_deadline_gives_the_same_text():
    w, screen = find_screen()
    w.set_deadline(0)

    w.tap(screen.id, "Отмена")

    assert w.chat.msgs[screen.id].text == CANCELLED and w.rows(screen.id) == []


def test_find_timeout_removes_the_button_and_keeps_the_text(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_search_timeout", 0)
    w = B()

    async def go():
        (screen,) = await w.acommand("search")
        await asyncio.sleep(0.05)
        return screen

    screen = run(go())

    assert w.chat.msgs[screen.id].text == FIND and w.rows(screen.id) == []
    assert w.mode() is None


def test_sent_query_removes_the_button_and_keeps_the_find_text():
    w, screen = find_screen()

    w.say("борщ")

    assert w.chat.msgs[screen.id].text == FIND and w.rows(screen.id) == []
    assert w.api.searched == [(ALLOWED, "борщ", 0)]


def test_link_in_search_mode_removes_the_button_and_is_taken_as_a_video():
    w, screen = find_screen()
    w.api.links = [link(9)]

    w.say(TT + "abc")

    assert w.chat.msgs[screen.id].text == FIND and w.rows(screen.id) == []
    assert w.api.searched == [] and len(w.api.names("post_link")) == 1


@pytest.mark.parametrize(
    "name,args",
    [("archive", None), ("errors", None), ("search", "борщ"), ("tag", "4"), ("delete", "4")],
)
def test_command_in_search_mode_removes_the_button_and_keeps_the_find_text(name, args):
    w, screen = find_screen()

    w.command(name, args)

    assert w.chat.msgs[screen.id].text == FIND and w.rows(screen.id) == []


@pytest.mark.parametrize("code", ["op", "tg", "dl"])
def test_another_button_in_search_mode_removes_the_button_and_keeps_the_find_text(code):
    w, screen = find_screen()

    w.press(code, v=VID)

    assert w.chat.msgs[screen.id].text == FIND and w.rows(screen.id) == []


@pytest.mark.parametrize("code", ["fd", "hp", "hm"])
def test_old_home_button_is_only_acknowledged(code):
    w = B(video())
    old = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="old", callback_data="m:hm:0:0")]])
    w.chat.msgs[CARD] = Msg(CARD, "old screen", old)

    result = w.press(code, v=0)

    assert result.toast is None and result.new == [] and w.chat.edits == []
    assert w.chat.msgs[CARD].text == "old screen" and w.chat.msgs[CARD].markup is old
    assert w.mode() is None


MENU = [
    ("start", "Главный экран"), ("search", "Найти видео"), ("archive", "Все видео"), ("errors", "Что не обработалось"),
    ("note", "Заметка к видео"), ("tag", "Теги видео"), ("delete", "Удалить видео"), ("retry", "Повторить обработку"),
    ("help", "Как пользоваться"),
]


def menu_of(set_my_commands: AsyncMock) -> list[tuple[str, str]]:
    call = set_my_commands.await_args
    commands = call.args[0] if call.args else call.kwargs["commands"]
    return [(c.command, c.description) for c in commands]


def test_set_menu_registers_every_command_once():
    from app.bot import main

    bot = SimpleNamespace(set_my_commands=AsyncMock())

    asyncio.run(main.set_menu(bot))

    bot.set_my_commands.assert_awaited_once()
    assert menu_of(bot.set_my_commands) == MENU


def test_set_menu_failure_is_only_logged(caplog):
    from app.bot import main

    bot = SimpleNamespace(set_my_commands=AsyncMock(side_effect=RuntimeError("telegram down")))

    asyncio.run(main.set_menu(bot))

    bot.set_my_commands.assert_awaited_once()
    assert any(r.levelname in ("WARNING", "ERROR") for r in caplog.records)


def test_main_registers_the_new_menu_at_startup(monkeypatch):
    import redis.asyncio
    from bot_support import FakeRedis

    from app.bot import main as bot_main
    from app.config import settings

    set_my_commands, close = AsyncMock(), AsyncMock()

    class FakeDp:
        update = SimpleNamespace(outer_middleware=lambda m: None)
        storage = SimpleNamespace(close=close)

        def __init__(self, *a, **k):
            pass

        def include_router(self, r, *a):
            pass

        def __setitem__(self, k, v):
            pass

        async def start_polling(self, *a, **k):
            return None

    fake_bot = SimpleNamespace(session=SimpleNamespace(close=close), set_my_commands=set_my_commands)
    fake_r = FakeRedis()
    monkeypatch.setattr(settings, "telegram_bot_token", "123:token")
    monkeypatch.setattr(redis.asyncio.Redis, "from_url", classmethod(lambda cls, *a, **k: fake_r))
    monkeypatch.setattr(bot_main, "Bot", lambda *a, **k: fake_bot)
    monkeypatch.setattr(bot_main, "ApiClient", lambda *a, **k: SimpleNamespace(close=close))
    monkeypatch.setattr(bot_main, "Dispatcher", FakeDp)

    asyncio.run(bot_main.main())

    set_my_commands.assert_awaited_once()
    assert menu_of(set_my_commands) == MENU
