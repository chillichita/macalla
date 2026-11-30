"""Waiting for the text of a question: the prompt, cancelling, the timeout, links, media and over-long text."""

import time

import pytest
from aiogram.types import Location, Voice
from bot_support import ALLOWED

from unit.test_bot_ask_base import (
    CANCEL,
    CANCELLED,
    DEAD_CANCEL,
    LINK_SENT,
    NOT_TEXT,
    PROMPT,
    QUESTION,
    TIMED_OUT,
    TOO_LONG,
    WAITING,
    WRITE_AGAIN,
    harness,
)
from unit.test_bot_ux_a_base import OTHER, TT, link, video

NOTE_CANCELLED = "Заметка не сохранена: отменено."
MEDIA = {
    "voice": {"voice": Voice(file_id="f", file_unique_id="u", duration=3)},
    "location": {"location": Location(latitude=1.0, longitude=2.0)},
}


@pytest.fixture
def h(monkeypatch):
    with harness(monkeypatch, video(4)) as running:
        yield running


def prompted(h):
    (prompt,) = h.say("/ask")
    return prompt


def later(monkeypatch, seconds: float = 301):
    """Move the wall clock forward while the timer stays asleep, as after a restart that lost it."""
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + seconds)


@pytest.mark.parametrize("text", ["/ask", "/ask    "])
def test_ask_without_a_question_sends_the_prompt_with_cancel(h, text):
    (prompt,) = h.say(text)

    assert h.lines(prompt.id) == PROMPT and h.rows(prompt.id) == [[CANCEL]]
    assert h.api.calls == []


def test_ask_prompt_wait_time_follows_the_setting(h, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_ask_timeout", 600)

    prompt = prompted(h)

    assert h.lines(prompt.id)[-1] == "Жду 10 минут"


def test_ask_input_text_is_asked_and_the_prompt_loses_its_cancel_button(h):
    prompt = prompted(h)

    new = h.say(QUESTION)

    assert h.api.asked == [(ALLOWED, QUESTION)] and h.api.searched == []
    assert len(new) == 1 and new == h.waited()
    assert CANCEL not in h.labels(prompt.id)


def test_ask_input_ends_after_one_question(h):
    prompted(h)
    h.say(QUESTION)

    h.say("борщ")

    assert h.api.asked == [(ALLOWED, QUESTION)]
    assert [s[:2] for s in h.api.searched] == [(ALLOWED, "борщ")]


@pytest.mark.parametrize("text", ["спасибо", "привет", "45", "найти"])
def test_ask_input_takes_any_plain_text_as_the_question(h, text):
    prompted(h)

    h.say(text)

    assert h.api.asked == [(ALLOWED, text)] and h.api.searched == []


def test_ask_input_cancel_closes_the_prompt(h):
    prompt = prompted(h)

    h.tap(prompt.id, CANCEL)
    h.say("борщ")

    assert h.lines(prompt.id) == [CANCELLED] and CANCEL not in h.labels(prompt.id)
    assert h.api.asked == [] and h.api.searched != []


def test_ask_input_is_still_open_just_before_five_minutes(h, monkeypatch):
    prompted(h)
    later(monkeypatch, 290)

    h.say(QUESTION)

    assert h.api.asked == [(ALLOWED, QUESTION)]


def test_ask_input_timeout_edits_the_prompt_and_offers_to_write_again(h, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_ask_timeout", 0)

    prompt = prompted(h)

    assert h.lines(prompt.id) == [TIMED_OUT] and h.rows(prompt.id) == [[WRITE_AGAIN]]


def test_ask_text_after_the_input_timed_out_is_not_asked(h, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_ask_timeout", 0)
    prompted(h)

    h.say("борщ")

    assert h.api.asked == [] and [s[:2] for s in h.api.searched] == [(ALLOWED, "борщ")]


def test_ask_write_again_reopens_the_input(h, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_ask_timeout", 0)
    prompt = prompted(h)
    monkeypatch.setattr(settings, "bot_ask_timeout", 300)

    (again,) = h.tap(prompt.id, WRITE_AGAIN).new
    shown = h.lines(again.id)
    h.say(QUESTION)

    assert shown == PROMPT
    assert h.api.asked == [(ALLOWED, QUESTION)]


def test_ask_text_after_a_lost_timeout_is_neither_asked_nor_searched(h, monkeypatch):
    prompted(h)
    later(monkeypatch)

    new = h.say("поздно")

    assert h.api.asked == [] and h.api.searched == []
    (notice,) = new
    assert h.lines(notice.id) == [TIMED_OUT] and h.rows(notice.id) == [[WRITE_AGAIN]]


def test_ask_write_again_under_a_lost_timeout_notice_reopens_the_input(h, monkeypatch):
    prompted(h)
    later(monkeypatch)
    (notice,) = h.say("поздно")

    h.tap(notice.id, WRITE_AGAIN)
    h.say(QUESTION)

    assert h.api.asked == [(ALLOWED, QUESTION)]


def test_ask_link_after_a_lost_timeout_is_taken_as_a_video(h, monkeypatch):
    prompted(h)
    later(monkeypatch)
    h.api.links = [link(13)]

    h.say(TT + "abc")

    assert len(h.api.names("post_link")) == 1 and h.api.asked == []


@pytest.mark.parametrize("lost", ["deadline", "state"])
def test_ask_old_cancel_after_the_time_ran_out_says_so(h, monkeypatch, lost):
    prompt = prompted(h)
    if lost == "deadline":
        later(monkeypatch)
    else:
        h.clear_state()

    result = h.tap(prompt.id, CANCEL)

    assert result.toast == DEAD_CANCEL or DEAD_CANCEL in h.lines(prompt.id)
    assert h.api.asked == []


def test_ask_link_during_input_cancels_it_and_is_taken_as_a_video(h):
    prompt = prompted(h)
    h.api.links = [link(13)]

    h.say(TT + "abc")

    assert h.lines(prompt.id) == [LINK_SENT]
    assert h.api.names("post_link") == [("post_link", ALLOWED, TT + "abc")]
    assert h.api.asked == []


def test_ask_input_is_closed_after_a_link(h):
    prompted(h)
    h.api.links = [link(13)]
    h.say(TT + "abc")

    h.say("борщ")

    assert h.api.asked == [] and [s[:2] for s in h.api.searched] == [(ALLOWED, "борщ")]


@pytest.mark.parametrize("kind", MEDIA)
def test_ask_non_text_during_input_says_it_waits_and_keeps_the_input(h, kind):
    prompted(h)

    (answer,) = h.send(**MEDIA[kind])
    shown = h.lines(answer.id)
    h.say(QUESTION)

    assert shown == [NOT_TEXT]
    assert h.api.asked == [(ALLOWED, QUESTION)]


def test_ask_non_text_after_a_lost_timeout_gets_the_timeout_notice(h, monkeypatch):
    prompted(h)
    later(monkeypatch)

    new = h.send(**MEDIA["voice"])

    assert [h.lines(m.id) for m in new] == [[TIMED_OUT]]
    assert h.rows(new[0].id) == [[WRITE_AGAIN]]


@pytest.mark.parametrize(
    "action", ["/archive", "/errors", "/tags", "/start", "/help", "/search суп", "/search", "/foo", "Архив",
               "По тегам", "/note 4"],
)
def test_ask_input_is_cancelled_by_any_other_command_or_bottom_button(h, action):
    prompt = prompted(h)

    h.say(action)

    assert h.lines(prompt.id) == [CANCELLED]
    assert h.api.asked == []


def test_ask_text_after_a_command_is_searched_not_asked(h):
    prompted(h)
    h.say("/archive")

    h.say("борщ")

    assert h.api.asked == [] and [s[:2] for s in h.api.searched] == [(ALLOWED, "борщ")]


def test_ask_input_is_cancelled_by_an_inline_button(h):
    (found,) = h.say("борщ")
    prompt = prompted(h)

    h.tap(found.id, "#4")
    h.say("суп")

    assert h.lines(prompt.id) == [CANCELLED] and h.api.asked == []


def test_ask_command_cancels_an_open_note_input(h):
    (card,) = h.say("4")
    (note,) = h.tap(card.id, "Заметка").new
    h.say("/ask")

    h.say(QUESTION)

    assert h.lines(note.id) == [NOTE_CANCELLED]
    assert h.api.asked == [(ALLOWED, QUESTION)] and h.api.names("patch_note") == []


def test_ask_input_is_replaced_by_a_note_input(h):
    (card,) = h.say("4")
    prompt = prompted(h)

    h.tap(card.id, "Заметка")
    h.say("моя заметка")

    assert h.lines(prompt.id) == [CANCELLED] and h.api.asked == []
    assert h.api.videos[4]["user_note"] == "моя заметка"


def test_ask_second_prompt_closes_the_first(h):
    first = prompted(h)

    second = prompted(h)

    assert h.lines(first.id) == [CANCELLED] and h.lines(second.id) == PROMPT


def test_ask_command_with_a_question_during_input_cancels_it_and_asks(h):
    prompt = prompted(h)

    h.say(f"/ask {QUESTION}")

    assert h.lines(prompt.id) == [CANCELLED] and h.api.asked == [(ALLOWED, QUESTION)]


def test_ask_over_long_question_in_input_is_refused_and_the_input_stays_open(h):
    prompted(h)

    h.say("я" * 1001)
    h.one(TOO_LONG)
    h.say("короче")

    assert h.api.asked == [(ALLOWED, "короче")] and h.api.searched == []


def test_ask_question_of_exactly_1000_characters_in_input_is_asked(h):
    prompted(h)

    h.say("я" * 1000)

    assert h.api.asked == [(ALLOWED, "я" * 1000)]


def test_ask_command_with_an_over_long_question_is_refused(h):
    h.say("/ask " + "я" * 1001)

    h.one(TOO_LONG)
    assert h.api.asked == [] and h.holding(WAITING[0]) == []


def test_ask_input_of_one_user_does_not_take_another_users_text(h):
    prompted(h)

    h.say("борщ", uid=OTHER)

    assert h.api.asked == [] and [s[:2] for s in h.api.searched] == [(OTHER, "борщ")]
