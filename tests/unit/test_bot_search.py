"""Plain text as a search, thanks and greetings, the Find screen without a wait mode and expired inputs."""

import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from aiogram.methods import EditMessageReplyMarkup, EditMessageText, SendMessage
from aiogram.types import ReplyKeyboardMarkup
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import (
    OTHER,
    TT,
    VID,
    World,
    lines,
    link,
    patch_settings,
    plain,
    rows,
    run,
    video,
)
from unit.test_bot_ux_a_input import METHOD, TIMED_OUT
from unit.test_bot_ux_b_base import NEXT, UNAVAILABLE, B, numbered
from unit.test_bot_ux_c_base import AGAIN, to_video
from unit.test_bot_wiring import button, feed, msg, setup

THANKS = ("спасибо", "спс", "дякую", "thanks")
GREETINGS = ("привет", "здравствуйте", "привіт", "hello", "hi")
THANKS_REPLY = "\U0001F60A Всегда пожалуйста! Присылайте ещё ссылки"
GREETING_REPLY = "\U0001F44B Привет! Пришлите ссылку на видео TikTok или Instagram или слово для поиска"
PLACEHOLDER = "Ссылка TikTok, Instagram или слово для поиска"
NOTHING = "Ничего не найдено. Попробуйте другое слово или пришлите ссылку."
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
OLD_PROMPT = 77


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def assert_bottom_keyboard(markup):
    assert isinstance(markup, ReplyKeyboardMarkup), markup
    assert [[b.text for b in row] for row in markup.keyboard] == [["Архив", "По тегам"]]
    assert markup.input_field_placeholder == PLACEHOLDER


def header(w: World, on: int) -> str:
    return lines(w.chat.msgs[on].text)[0]


@pytest.mark.parametrize(
    "text",
    ["борщ", "красный борщ", "архив", "найти", "Архив рецептов", "Найти борщ", "что такое /foo", "борщ 1/2"],
)
def test_on_text_without_a_link_searches_the_text_as_written(text):
    w = B(video())

    new = w.say(text)

    assert w.api.searched == [(ALLOWED, text, 0)]
    assert new[0].sent.startswith("⏳ Ищу…") and w.api.names("post_link") == []


def test_on_text_search_shows_the_results_and_remembers_the_page():
    w = B(video(title="борщ"))

    (m,) = w.say("борщ")

    assert header(w, m.id) == "По запросу «борщ»: 1" and w.rows(m.id) == [["#4"], ["Спросить архив"]]
    assert w.results_state() == {"q": "борщ", "offset": 0, "errors": False}
    assert w.mode() is None


def test_on_text_search_can_be_paged():
    w = B(*numbered(7))
    (m,) = w.say("видео")

    w.tap(m.id, NEXT)

    assert w.api.searched[-1] == (ALLOWED, "видео", 5)


def test_on_text_second_word_is_searched_again():
    w = B(video(title="борщ"))

    w.say("борщ")
    w.say("суп")

    assert w.api.searched == [(ALLOWED, "борщ", 0), (ALLOWED, "суп", 0)]


def test_on_text_search_asks_only_for_the_current_users_videos():
    w = B(video(), uid=OTHER)

    w.say("борщ")

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}


def test_on_text_over_long_query_is_cut_to_200_characters():
    w = B(video())

    w.say("а" * 300)

    ((_, q, _offset),) = w.api.searched
    assert 0 < len(q) <= 200


def test_on_text_search_without_matches_says_nothing_found():
    w = B(video(title="борщ"))

    (m,) = w.say("уха")

    assert w.text(m.id) == NOTHING and w.rows(m.id) == [["Спросить архив"]]


def test_on_text_search_during_a_server_failure_says_the_service_is_unavailable():
    w = B(video())
    w.api.errors["search"] = api_error("api_unavailable", 0)

    new = w.say("борщ")

    assert UNAVAILABLE in [plain(m.text) for m in new]


def test_on_text_unsupported_platform_link_is_not_searched():
    w = B(video())

    w.say("https://youtu.be/abc")

    assert w.api.searched == []


def test_on_text_words_with_a_link_are_taken_as_a_video_not_searched():
    w = B(video())
    w.api.links = [link(9)]

    w.say(f"смотри борщ {TT}abc")

    assert len(w.api.names("post_link")) == 1 and w.api.searched == []


@pytest.mark.parametrize("query", ["45", "#45"])
def test_on_text_number_of_the_only_match_shows_its_card(query):
    w = B(video(45, title="Борщ"))

    (m,) = w.say(query)

    assert "Борщ" in w.text(m.id) and "Удалить" in w.labels(m.id)


@pytest.mark.parametrize("query", ["45", "#45"])
def test_on_text_number_with_word_matches_puts_the_open_button_first(query):
    w = B(video(45, title="Борщ"), video(7, title="рецепт #45"))

    (m,) = w.say(query)

    assert w.rows(m.id)[0] == ["Открыть видео #45"]


def test_search_command_with_a_thanks_word_searches_it():
    w = B(video())

    w.command("search", "спасибо")

    assert w.api.searched == [(ALLOWED, "спасибо", 0)]


def test_plain_text_through_the_dispatcher_is_searched():
    dp, bot, api, calls = setup()
    api.search = AsyncMock(return_value={"items": [], "total": 0})

    feed(dp, bot, msg("борщ"))

    assert api.search.await_args.args[:2] == (ALLOWED, "борщ")
    assert api.post_link.await_count == 0


def test_messages_list_the_thanks_and_greeting_words():
    from app.bot import messages

    assert messages.THANKS == THANKS and messages.GREETINGS == GREETINGS


@pytest.mark.parametrize(
    "text,word",
    [("спасибо", "спасибо"), ("Спасибо!!! \U0001F64F", "спасибо"), ("СПАСИБО", "спасибо"), ("  спс  ", "спс"),
     ("дякую)", "дякую"), ("Thanks.", "thanks"), ("«спасибо»", "спасибо"),
     ("❤️ спасибо \U0001F44D\U0001F3FD", "спасибо")],
)
def test_on_text_thanks_alone_gets_the_welcome_with_a_search_button(text, word):
    w = B(video())

    (m,) = w.say(text)

    assert m.sent == THANKS_REPLY and w.rows(m.id) == [[f"Искать «{word}»"]]
    cb = w.data(m.id, f"Искать «{word}»")
    assert (cb.a, cb.i) == ("sw", (THANKS + GREETINGS).index(word))
    assert w.api.calls == []


@pytest.mark.parametrize(
    "text,word",
    [("привет", "привет"), ("Здравствуйте!", "здравствуйте"), ("привіт \U0001F44B", "привіт"), ("HELLO", "hello"),
     ("hi", "hi"), ("\U0001F468‍\U0001F469‍\U0001F467 Привет", "привет")],
)
def test_on_text_greeting_alone_gets_the_greeting_with_a_search_button(text, word):
    w = B(video())

    (m,) = w.say(text)

    assert m.sent == GREETING_REPLY and w.rows(m.id) == [[f"Искать «{word}»"]]
    cb = w.data(m.id, f"Искать «{word}»")
    assert (cb.a, cb.i) == ("sw", (THANKS + GREETINGS).index(word))
    assert w.api.calls == []


@pytest.mark.parametrize(
    "text",
    ["спасибо за рецепт", "приветствие", "спасибо спасибо", "привет борщ", "thank", "hit", "hi5"],
)
def test_on_text_that_is_more_than_one_listed_word_is_searched(text):
    w = B(video())

    w.say(text)

    assert w.api.searched == [(ALLOWED, text, 0)]


@pytest.mark.parametrize("text,word", [("СПАСИБО!!!", "спасибо"), ("Привет \U0001F44B", "привет"), ("hi!", "hi")])
def test_search_word_button_turns_the_same_message_into_results(text, word):
    w = B(video(title=word))
    (m,) = w.say(text)

    result = w.tap(m.id, f"Искать «{word}»")

    assert result.new == [] and header(w, m.id) == f"По запросу «{word}»: 1"
    assert w.api.searched == [(ALLOWED, word, 0)]


def test_search_word_button_results_can_be_paged():
    w = B(*[video(i, title="привет") for i in range(1, 8)])
    (m,) = w.say("привет")
    w.tap(m.id, "Искать «привет»")

    w.tap(m.id, NEXT)

    assert w.api.searched[-1] == (ALLOWED, "привет", 5)
    assert w.results_state() == {"q": "привет", "offset": 5, "errors": False}


def test_search_word_button_without_matches_says_nothing_found():
    w = B(video(title="борщ"))
    (m,) = w.say("спасибо")

    w.tap(m.id, "Искать «спасибо»")

    assert w.text(m.id) == NOTHING and w.rows(m.id) == [["Спросить архив"]]


def test_search_word_button_asks_only_for_the_current_users_videos():
    w = B(video(), uid=OTHER)
    (m,) = w.say("спасибо")

    w.tap(m.id, "Искать «спасибо»")

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}


@pytest.mark.parametrize("text", ["спасибо", "привет"])
def test_thanks_or_greeting_during_a_note_input_is_saved_as_the_note(text):
    w = World(video(user_note=None))
    w.press("nt")

    w.say(text)

    assert w.api.videos[VID]["user_note"] == text


@pytest.mark.parametrize("emoji,reply", [("\U0001F44B", GREETING_REPLY), ("\U0001F60A", THANKS_REPLY)])
def test_messages_use_each_new_emoji_in_its_one_reply_only(emoji, reply):
    from app.bot.messages import MESSAGES

    assert [v for v in MESSAGES["ru"].values() if emoji in v] == [reply]


@pytest.mark.parametrize("text,command", [("Найти", False), ("/search", True)])
def test_find_screen_has_the_agreed_text_and_the_bottom_keyboard_and_waits_for_nothing(text, command):
    dp, bot, api, calls = setup()
    api.search = AsyncMock(return_value={"items": [], "total": 0})

    feed(dp, bot, msg(text, command=command))

    (screen,) = [c for c in calls if isinstance(c, SendMessage)]
    assert screen.text == FIND
    assert_bottom_keyboard(screen.reply_markup)
    assert asyncio.run(dp.fsm.get_context(bot, ALLOWED, ALLOWED).get_state()) is None
    assert api.search.await_count == 0


def test_help_ends_with_the_line_about_searching_by_text():
    from app.bot import handlers

    w = B()

    run(handlers.on_help(w.message("/help")))

    (m,) = w.chat.new
    assert m.sent == HELP
    assert_bottom_keyboard(m.markup)


def test_search_wait_mode_and_its_timeout_setting_are_removed():
    from app.bot.modes import Mode
    from app.config import Settings

    assert not hasattr(Mode, "search") and "bot_search_timeout" not in Settings.model_fields


def old_search_mode(deadline_in: float = 60, prompt: int = OLD_PROMPT):
    """Return a dispatcher whose storage holds the search wait mode as the previous version saved it."""
    dp, bot, api, calls = setup()
    api.search = AsyncMock(return_value={"items": [], "total": 0})
    state = dp.fsm.get_context(bot, ALLOWED, ALLOWED)

    async def seed():
        await state.set_state("Mode:search")
        await state.update_data(mode={
            "kind": "search", "vid": 0, "chat": ALLOWED, "msg": prompt, "ref": None, "ask": "search_ask",
            "token": 1, "deadline": time.time() + deadline_in,
        })

    asyncio.run(seed())
    return dp, bot, api, calls, state


def assert_old_search_mode_is_gone(calls, state):
    edits = [
        c for c in calls
        if isinstance(c, (EditMessageText, EditMessageReplyMarkup)) and c.message_id == OLD_PROMPT
    ]
    assert edits and not edits[-1].reply_markup

    async def read():
        return await state.get_state(), (await state.get_data()).get("mode")

    assert asyncio.run(read()) == (None, None)


@pytest.mark.parametrize("deadline_in", [60, -60], ids=["fresh", "expired"])
def test_old_search_mode_text_is_searched_and_the_cancel_button_removed(deadline_in):
    dp, bot, api, calls, state = old_search_mode(deadline_in)

    feed(dp, bot, msg("борщ"))

    assert api.search.await_args.args[:2] == (ALLOWED, "борщ")
    assert_old_search_mode_is_gone(calls, state)


@pytest.mark.parametrize(
    "update",
    [msg("/archive", command=True), msg("Архив"), msg(TT + "abc"), button("n:op:4:0")],
    ids=["command", "bottom_button", "link", "inline_button"],
)
def test_old_search_mode_is_dropped_by_any_other_action(update):
    dp, bot, api, calls, state = old_search_mode()

    feed(dp, bot, update)

    assert api.search.await_count == 0
    assert_old_search_mode_is_gone(calls, state)


def test_old_search_cancel_button_still_says_cancelled():
    # 50 is the message that the button helper presses on.
    dp, bot, api, calls, state = old_search_mode(prompt=50)

    feed(dp, bot, button("n:cx:0:2"))

    edits = [c for c in calls if isinstance(c, EditMessageText)]
    assert edits and edits[-1].text == "Поиск отменён" and not edits[-1].reply_markup
    assert asyncio.run(state.get_state()) is None


def expired_input(kind: str):
    """Start an input and move its deadline into the past, as after a restart that lost the timer."""
    w = B(video())
    (prompt,) = w.press({"note": "nt", "tag": "ta"}[kind]).new
    w.set_deadline(time.time() - 1)
    return w, prompt


@pytest.mark.parametrize("text", ["поздно", "45"])
@pytest.mark.parametrize("kind", ["note", "tag"])
def test_text_after_a_lost_timeout_is_neither_searched_nor_saved(kind, text):
    w, prompt = expired_input(kind)

    w.say(text)

    assert w.api.searched == [] and w.api.names(METHOD[kind]) == []
    assert w.text(prompt.id) == TIMED_OUT[kind] and w.mode() is None


@pytest.mark.parametrize("kind", ["note", "tag"])
def test_text_after_a_lost_timeout_gets_a_new_timeout_message_with_both_buttons(kind):
    w, _ = expired_input(kind)

    new = w.say("поздно")

    (m,) = new
    assert plain(m.text) == TIMED_OUT[kind] and rows(m.markup) == [[AGAIN], [to_video()]]


@pytest.mark.parametrize("kind", ["note", "tag"])
def test_write_again_under_the_new_timeout_message_reopens_the_same_input(kind):
    w, _ = expired_input(kind)
    (m,) = w.say("поздно")

    (prompt,) = w.tap(m.id, AGAIN).new

    assert (w.mode()["kind"], w.mode()["vid"], w.mode()["msg"]) == (kind, VID, prompt.id)


@pytest.mark.parametrize("kind", ["note", "tag"])
def test_link_after_a_lost_timeout_is_taken_as_a_video(kind):
    w, _ = expired_input(kind)
    w.api.links = [link(13)]

    new = w.say(TT + "abc")

    assert len(w.api.names("post_link")) == 1 and w.api.names(METHOD[kind]) == []
    assert w.api.searched == [] and w.mode() is None
    assert TIMED_OUT[kind] not in [plain(m.text) for m in new]


def test_search_over_the_count_cap_shows_the_total_with_a_plus():
    w = B(video(title="борщ"))
    found = w.api.search

    async def capped(tg, q, limit=10, offset=0):
        return {**await found(tg, q, limit, offset), "total": 1000, "capped": True}

    w.api.search = capped

    (m,) = w.say("борщ")

    assert header(w, m.id) == "По запросу «борщ»: 1000+"
    assert lines(w.chat.msgs[m.id].text)[-1] == "Показано 1–1 из 1000+"
