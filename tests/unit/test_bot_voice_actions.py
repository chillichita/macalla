"""What the bot does with a recognized phrase outside an input: first words, the buttons and old buttons."""

import pytest
from bot_support import ALLOWED, api_error

from unit.test_bot_ask_base import DAILY
from unit.test_bot_ux_a_base import OTHER, buttons, video
from unit.test_bot_voice_base import (
    ASK,
    CANCEL,
    CANCELLED,
    CHOICE_ROWS,
    FIND,
    REPEAT_ASK,
    REPEAT_FIND,
    STALE,
    WHAT,
    asked,
    queries,
    recognized,
    speak,
    voice_harness,
)

ANSWER = "Сварите борщ #4."
NOTHING = "Ничего не найдено. Попробуйте другое слово или пришлите ссылку."
EDGES = " .,:;!?…«»\"'—–-"
PHRASE = "борщ со свёклой"


@pytest.fixture
def h(monkeypatch):
    with voice_harness(monkeypatch, video(4), video(12, title="Суп")) as running:
        yield running


def idle(h) -> bool:
    return h.api.searched == [] and h.api.asked == []


@pytest.mark.parametrize(
    "phrase",
    ["найди борщ", "Найди борщ.", "НАЙДИ, борщ", "«Найди» борщ", "найди: борщ!", "Покажи борщ", "покажи... борщ",
     "Знайди борщ", "ЗНАЙДИ! борщ?"],
)
def test_voice_search_word_searches_the_rest_of_the_phrase_at_once(h, phrase):
    m, more = speak(h, phrase)

    assert [q.strip(EDGES) for q in queries(h)] == ["борщ"] and h.api.asked == []
    assert h.lines(m.id) == [recognized(phrase)] and h.labels(m.id) == []
    (found,) = more
    assert "#4" in h.labels(found.id)


def test_voice_search_passes_every_word_after_the_command(h):
    speak(h, "найди борщ со свёклой")

    assert queries(h) == [PHRASE]


def test_voice_search_without_results_offers_to_ask_the_archive(h):
    h.api.hits["уха"] = []

    m, (found,) = speak(h, "найди уха")

    assert h.lines(found.id) == [NOTHING] and h.labels(found.id) == [ASK]
    assert h.lines(m.id) == [recognized("найди уха")]


@pytest.mark.parametrize(
    "phrase",
    ["спроси что приготовить", "Спроси, что приготовить?", "ПОДСКАЖИ что приготовить.",
     "подскажи: что приготовить", "Спитай что приготовить", "«Спитай!» что приготовить"],
)
def test_voice_ask_word_asks_the_rest_of_the_phrase_at_once(h, phrase):
    m, more = speak(h, phrase)

    assert [q.strip(EDGES) for q in asked(h)] == ["что приготовить"] and h.api.searched == []
    assert h.lines(m.id) == [recognized(phrase)] and h.labels(m.id) == []
    (answer,) = more
    assert ANSWER in h.lines(answer.id)


def test_voice_ask_over_the_daily_limit_says_when_to_ask_again(h):
    h.api.errors["ask"] = api_error("daily_limit", 429, 12000)

    m, _ = speak(h, "спроси что приготовить")

    h.one(DAILY)
    assert h.lines(m.id) == [recognized("спроси что приготовить")]


@pytest.mark.parametrize(
    "phrase,line",
    [("Найди", REPEAT_FIND), ("Покажи", REPEAT_FIND), ("Знайди", REPEAT_FIND), ("Спроси", REPEAT_ASK),
     ("Подскажи", REPEAT_ASK), ("Спитай", REPEAT_ASK)],
)
def test_voice_command_word_alone_asks_to_repeat_without_buttons(h, phrase, line):
    m, more = speak(h, phrase)

    assert h.lines(m.id) == [recognized(phrase), line]
    assert h.labels(m.id) == [] and more == [] and idle(h)


@pytest.mark.parametrize(
    "phrase,line",
    [("найди.", REPEAT_FIND), ("НАЙДИ!", REPEAT_FIND), ("найди ...", REPEAT_FIND), ("спроси?", REPEAT_ASK),
     ("«Спроси».", REPEAT_ASK)],
)
def test_voice_command_word_with_only_punctuation_asks_to_repeat(h, phrase, line):
    m, more = speak(h, phrase)

    assert h.lines(m.id)[-1] == line
    assert h.labels(m.id) == [] and more == [] and idle(h)


@pytest.mark.parametrize(
    "phrase",
    [PHRASE, "что приготовить на ужин", "как варить борщ", "найдите борщ", "спросить про борщ", "поищи борщ",
     "пожалуйста найди борщ", "борщ найди", "суп"],
)
def test_voice_other_phrase_offers_to_ask_or_to_find_and_does_nothing_yet(h, phrase):
    m, more = speak(h, phrase)

    assert h.lines(m.id) == [recognized(phrase), WHAT]
    assert h.rows(m.id) == CHOICE_ROWS and more == [] and idle(h)


def test_voice_ask_button_asks_the_whole_phrase_in_a_new_message(h):
    m, _ = speak(h, "что приготовить на ужин")

    result = h.tap(m.id, ASK)

    assert asked(h) == ["что приготовить на ужин"] and h.api.searched == []
    (answer,) = result.new
    assert ANSWER in h.lines(answer.id)
    assert h.lines(m.id)[0] == recognized("что приготовить на ужин")


def test_voice_find_button_searches_the_whole_phrase_in_a_new_message(h):
    m, _ = speak(h, PHRASE)

    result = h.tap(m.id, FIND)

    assert queries(h) == [PHRASE] and h.api.asked == []
    (found,) = result.new
    assert "#4" in h.labels(found.id)
    assert h.lines(m.id)[0] == recognized(PHRASE)


def test_voice_cancel_button_closes_the_phrase_and_does_nothing(h):
    m, _ = speak(h, PHRASE)

    result = h.tap(m.id, CANCEL)

    assert h.lines(m.id) == [CANCELLED] and h.labels(m.id) == []
    assert result.new == [] and idle(h)


@pytest.mark.parametrize("label", [ASK, FIND, CANCEL])
def test_voice_button_pressed_after_cancel_is_stale_and_does_nothing(h, label):
    m, _ = speak(h, PHRASE)
    old = h.tg.msgs[m.id].markup
    h.tap(m.id, CANCEL)
    h.tg.msgs[m.id].markup = old

    result = h.tap(m.id, label)

    assert result.toast == STALE and result.new == [] and idle(h)


@pytest.mark.parametrize("label", [ASK, FIND])
def test_voice_button_after_lost_state_never_acts_on_another_phrase(h, label):
    m, _ = speak(h, PHRASE)
    h.clear_state()
    h.kv.data.clear()

    result = h.tap(m.id, label)

    acted = asked(h) + queries(h)
    assert acted == [PHRASE] or (acted == [] and result.toast == STALE)


def test_voice_button_of_an_older_phrase_never_acts_on_the_newer_one(h):
    old, _ = speak(h, "первая фраза")
    speak(h, "вторая фраза")

    result = h.tap(old.id, FIND)

    assert queries(h) == ["первая фраза"] or (queries(h) == [] and result.toast == STALE)


def test_voice_phrase_of_another_user_does_not_replace_mine(h):
    mine, _ = speak(h, "моя фраза")
    speak(h, "чужая фраза", uid=OTHER)

    h.tap(mine.id, FIND)

    assert [entry[:2] for entry in h.api.searched] == [(ALLOWED, "моя фраза")]


def test_voice_long_search_command_is_cleaned_before_it_is_cut(h):
    speak(h, "найди " + "про " * 60 + "борщ")

    assert queries(h) == ["борщ"]


def test_voice_find_button_with_a_long_phrase_is_cleaned_before_it_is_cut(h):
    m, _ = speak(h, "про " * 60 + "борщ")

    h.tap(m.id, FIND)

    assert queries(h) == ["борщ"]


def test_voice_long_search_without_filler_words_is_cut_to_200_characters(h):
    rest = " ".join(f"слово{i}" for i in range(8)) + " " + "я" * 300

    speak(h, "найди " + rest)

    (q,) = queries(h)
    assert 0 < len(q) <= 200 and q.startswith("слово0")


def test_voice_long_question_is_asked_whole(h):
    rest = "что приготовить " * 20 + "на ужин"

    speak(h, "спроси " + rest)

    assert asked(h) == [rest]


def test_voice_choice_buttons_fit_the_callback_data_limit_with_a_long_phrase(h):
    m, _ = speak(h, "борщ " * 80)

    data = [b.callback_data for b in buttons(h.tg.msgs[m.id].markup)]
    assert h.rows(m.id) == CHOICE_ROWS and all(len(d.encode()) <= 64 for d in data)
