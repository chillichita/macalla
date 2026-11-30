"""Asking from the three entry points, waiting for the answer and showing it, refusals and failures."""

import pytest
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_ask_base import (
    ASK,
    ASK_AGAIN,
    DAILY,
    FAILED,
    NOT_FOUND,
    NOT_FOUND_AT_ALL,
    NOTHING_TO_ASK,
    PENDING,
    QUESTION,
    RATE,
    SEARCH_TEXT,
    STILL_ANSWERING,
    WAITING,
    harness,
    reply,
)
from unit.test_bot_ux_a_base import OTHER, plain, utf16, video

ANSWER = "Сварите борщ #4."
SHOWN = [f"Вопрос: {QUESTION}", ANSWER]
ENTRIES = ["command", "input", "button"]


@pytest.fixture
def h(monkeypatch):
    with harness(monkeypatch, video(4), video(12, title="Суп"), video(40, title="Паста")) as running:
        yield running


def enter(h, way: str, question: str = QUESTION):
    if way == "command":
        h.say(f"/ask {question}")
    elif way == "input":
        h.say("/ask")
        h.say(question)
    else:
        (found,) = h.say(question)
        h.tap(found.id, ASK)


def asked_message(h, question: str = QUESTION):
    """Ask with the command and return the message that became the outcome."""
    enter(h, "command", question)
    (m,) = h.waited()
    return m


@pytest.mark.parametrize("way", ENTRIES)
def test_ask_each_entry_asks_the_api_with_the_whole_question(h, way):
    enter(h, way)

    assert h.api.asked == [(ALLOWED, QUESTION)]


@pytest.mark.parametrize("way", ENTRIES)
def test_ask_each_entry_sends_a_waiting_message_that_becomes_the_answer(h, way):
    enter(h, way)

    (m,) = h.waited()
    assert h.lines(m.id) == SHOWN and h.labels(m.id) == ["#4"]


def test_ask_polls_the_returned_question_until_it_is_done(h):
    h.api.replies = [PENDING, PENDING, reply()]

    m = asked_message(h)

    assert len(h.api.polled) == 3 and len(set(h.api.polled)) == 1
    assert h.api.polled[0][1] in h.api.questions
    assert h.lines(m.id) == SHOWN


def test_ask_answer_replaces_the_waiting_message_without_another_message(h):
    new = h.say(f"/ask {QUESTION}")

    assert len(new) == 1


def test_ask_partial_archive_says_how_many_videos_were_considered(h):
    h.api.replies = [reply(used=2, total=5)]

    m = asked_message(h)

    assert h.lines(m.id) == [*SHOWN, "Учтены 2 из 5 видео"]


def test_ask_question_of_200_characters_is_shown_whole(h):
    question = "я" * 200

    m = asked_message(h, question)

    assert h.lines(m.id)[0] == f"Вопрос: {question}"


def test_ask_longer_question_is_shown_cut_to_200_characters_but_sent_whole(h):
    question = "я" * 150 + "ю" * 150

    m = asked_message(h, question)

    shown = h.lines(m.id)[0].removeprefix("Вопрос: ")
    assert len(shown) <= 200 and question.startswith(shown[:199])
    assert h.api.asked == [(ALLOWED, question)]


def test_ask_answer_and_question_are_escaped(h):
    h.api.replies = [reply(answer="<b>ответ</b> & всё")]

    m = asked_message(h, "<i>вопрос</i>")

    assert h.lines(m.id) == ["Вопрос: <i>вопрос</i>", "<b>ответ</b> & всё"]


def test_ask_very_long_answer_fits_one_telegram_message_and_keeps_its_button(h):
    h.api.replies = [reply(answer="слово " * 1500)]

    m = asked_message(h)

    assert utf16(plain(h.tg.msgs[m.id].text)) <= 4096
    assert h.lines(m.id)[0] == f"Вопрос: {QUESTION}" and h.labels(m.id) == ["#4"]


def test_ask_answer_has_at_most_ten_video_buttons(monkeypatch):
    ids = list(range(1, 13))
    with harness(monkeypatch, *[video(i) for i in ids]) as h:
        h.api.replies = [reply(ids=ids)]

        m = asked_message(h)

        labels = h.labels(m.id)
    assert len(labels) == 10 and set(labels) <= {f"#{i}" for i in ids}


def test_ask_number_button_sends_the_card_as_a_new_message_and_keeps_the_answer(h):
    h.api.replies = [reply(ids=[4, 12])]
    m = asked_message(h)
    before = (h.tg.msgs[m.id].text, h.rows(m.id))

    result = h.tap(m.id, "#12")

    (card,) = result.new
    assert "Суп" in plain(card.text) and "Удалить" in h.labels(card.id)
    assert (h.tg.msgs[m.id].text, h.rows(m.id)) == before
    assert h.api.names("get_video")[-1] == ("get_video", ALLOWED, 12)


def test_ask_number_button_of_a_deleted_video_toasts_and_keeps_the_answer(h):
    m = asked_message(h)
    before = (h.tg.msgs[m.id].text, h.rows(m.id))
    del h.api.videos[4]

    result = h.tap(m.id, "#4")

    assert result.toast == "❗ Видео уже удалено" and result.new == []
    assert (h.tg.msgs[m.id].text, h.rows(m.id)) == before


def test_ask_not_found_with_search_results_offers_the_text_search(h):
    h.api.replies = [reply(found=False, answer="", ids=[])]

    m = asked_message(h)

    assert NOT_FOUND in h.lines(m.id) and NOT_FOUND_AT_ALL not in h.lines(m.id)
    assert h.labels(m.id) == [SEARCH_TEXT]
    assert (ALLOWED, QUESTION) in [s[:2] for s in h.api.searched]


def test_ask_not_found_with_an_empty_search_offers_no_button(h):
    h.api.replies = [reply(found=False, answer="", ids=[])]
    h.api.hits[QUESTION] = []

    m = asked_message(h)

    assert NOT_FOUND_AT_ALL in h.lines(m.id) and h.labels(m.id) == []


def test_ask_text_search_button_shows_the_search_results_of_the_question(h):
    h.api.replies = [reply(found=False, answer="", ids=[])]
    m = asked_message(h)

    h.tap(m.id, SEARCH_TEXT)

    h.one(f"По запросу «{QUESTION}»: 3")
    assert len(h.api.asked) == 1


@pytest.mark.parametrize("reason", ["llm_error", "expired", "queue_unavailable", "internal_error"])
def test_ask_failed_question_says_so_with_ask_again(h, reason):
    h.api.replies = [PENDING, reply("error", reason=reason)]

    m = asked_message(h)

    assert h.lines(m.id) == [FAILED] and h.labels(m.id) == [ASK_AGAIN]


def test_ask_gives_up_when_the_wait_is_over(h, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_ask_wait", 0)
    h.api.replies = [PENDING]

    m = asked_message(h)

    assert h.lines(m.id) == [FAILED] and h.labels(m.id) == [ASK_AGAIN]


def test_ask_polling_that_keeps_failing_ends_with_the_failure_message(h, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_ask_wait", 1)
    h.api.errors["get_question"] = api_error("api_unavailable", 0)

    m = asked_message(h)

    assert h.lines(m.id) == [FAILED] and h.labels(m.id) == [ASK_AGAIN]


@pytest.mark.parametrize(
    "code,status",
    [("queue_unavailable", 503), ("rate_limiter_unavailable", 503), ("api_unavailable", 0), ("internal_error", 500)],
)
def test_ask_service_failure_on_sending_says_so_with_ask_again(h, code, status):
    h.api.errors["ask"] = api_error(code, status)

    h.say(f"/ask {QUESTION}")

    assert h.labels(h.one(FAILED).id) == [ASK_AGAIN]
    assert h.holding(WAITING[0]) == [] and h.api.polled == []


@pytest.mark.parametrize(
    "error,text",
    [(api_error("daily_limit", 429, 12000), DAILY),
     (api_error("rate_limited", 429, 42), RATE),
     (api_error("question_pending", 409), STILL_ANSWERING),
     (api_error("archive_empty", 409), NOTHING_TO_ASK)],
    ids=["daily", "rate", "pending", "empty_archive"],
)
@pytest.mark.parametrize("way", ENTRIES)
def test_ask_refusal_is_explained_with_the_agreed_text(h, way, error, text):
    h.api.errors["ask"] = error

    enter(h, way)

    h.one(text)
    assert h.holding(WAITING[0]) == [] and h.api.polled == []


def test_ask_again_button_asks_the_same_question_and_shows_its_answer(h):
    h.api.replies = [reply("error", reason="llm_error"), reply()]
    m = asked_message(h)

    h.tap(m.id, ASK_AGAIN)

    assert h.api.asked == [(ALLOWED, QUESTION)] * 2
    h.one(ANSWER)


def test_ask_again_under_an_older_failure_asks_its_own_question(h):
    h.api.replies = [reply("error", reason="llm_error")]
    old = asked_message(h, "первый вопрос")
    h.say("/ask второй вопрос")

    h.tap(old.id, ASK_AGAIN)

    assert h.api.asked[-1] == (ALLOWED, "первый вопрос")


def test_ask_again_after_a_refused_send_asks_the_same_question(h):
    h.api.errors["ask"] = api_error("queue_unavailable", 503)
    h.say(f"/ask {QUESTION}")
    failed = h.one(FAILED)
    del h.api.errors["ask"]

    h.tap(failed.id, ASK_AGAIN)

    assert h.api.asked == [(ALLOWED, QUESTION)]
    h.one(ANSWER)


def test_ask_asks_and_polls_as_the_current_user(monkeypatch):
    with harness(monkeypatch, video(4), uid=OTHER) as h:
        enter(h, "command")
        (m,) = h.waited()

        h.tap(m.id, "#4")

        assert h.api.asked == [(OTHER, QUESTION)]
        assert {c[1] for c in h.api.calls} == {OTHER}


@pytest.mark.parametrize("text", ["/ask", f"/ask {QUESTION}"])
def test_ask_from_a_stranger_is_silent(h, text):
    new = h.say(text, uid=STRANGER)

    assert new == [] and h.api.calls == []
