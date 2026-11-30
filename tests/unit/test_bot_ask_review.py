"""Asking the archive: long texts, lost state, failures after sending and the settings that guard spending and logs."""

import pytest
from bot_support import api_error
from conftest import read

from unit.test_bot_ask_base import (
    ASK,
    ASK_AGAIN,
    FAILED,
    NOT_FOUND_AT_ALL,
    PROMPT,
    QUESTION,
    SEARCH_TEXT,
    TOO_LONG,
    harness,
    reply,
)
from unit.test_bot_ux_a_base import video

FIND = "Что ищем? Напишите слово."


@pytest.fixture
def h(monkeypatch):
    with harness(monkeypatch, video(4)) as running:
        yield running


def asked_message(h):
    h.say(f"/ask {QUESTION}")
    (m,) = h.waited()
    return m


def test_ask_one_failed_poll_does_not_lose_the_answer(h):
    real, failed = h.api.get_question, []

    async def flaky(tg, qid):
        if not failed:
            failed.append(qid)
            raise api_error("api_unavailable", 0)
        return await real(tg, qid)

    h.api.get_question = flaky

    m = asked_message(h)

    assert failed and "Сварите борщ #4." in h.lines(m.id)


def test_ask_answer_that_cannot_be_shown_ends_with_the_failure_message(h):
    h.api.replies = [reply(answer=None)]

    m = asked_message(h)

    assert h.lines(m.id) == [FAILED] and h.labels(m.id) == [ASK_AGAIN]


def test_ask_found_answer_is_not_kept_in_the_chat_state(h):
    asked_message(h)

    state = h.dp.fsm.get_context(h.bot, h.uid, h.uid)
    assert not h.loop.run_until_complete(state.get_data()).get("asks")


def test_ask_not_found_in_a_partial_archive_says_how_many_videos_were_considered(h):
    h.api.replies = [reply(found=False, answer="", ids=[], used=2, total=5)]

    m = asked_message(h)

    assert h.lines(m.id)[-1] == "Учтены 2 из 5 видео"


def test_ask_not_found_with_a_failed_search_check_offers_no_button(h):
    h.api.replies = [reply(found=False, answer="", ids=[])]
    h.api.errors["search"] = api_error("api_unavailable", 0)

    m = asked_message(h)

    assert h.lines(m.id) == [NOT_FOUND_AT_ALL] and h.labels(m.id) == []


def test_ask_text_search_button_after_lost_state_opens_the_search_prompt(h):
    h.api.replies = [reply(found=False, answer="", ids=[])]
    m = asked_message(h)
    h.clear_state()

    h.tap(m.id, SEARCH_TEXT)

    h.one(FIND)


def test_ask_again_button_after_lost_state_waits_for_a_question(h):
    h.api.replies = [reply("error", reason="llm_error")]
    m = asked_message(h)
    h.clear_state()

    result = h.tap(m.id, ASK_AGAIN)

    (prompt,) = result.new
    assert h.lines(prompt.id) == PROMPT and len(h.api.asked) == 1


def test_ask_button_under_a_long_search_asks_the_whole_text(h):
    text = " ".join(f"слово{i}" for i in range(60))
    h.api.hits = {}
    (m,) = h.say(text)

    h.tap(m.id, ASK)

    assert [q for _, q in h.api.asked] == [text]
    assert all(len(s[1]) <= 200 for s in h.api.searched)


def test_ask_button_under_a_search_longer_than_a_question_refuses_it(h):
    (m,) = h.say("я" * 1500)

    h.tap(m.id, ASK)

    h.one(TOO_LONG)
    assert h.api.asked == []


@pytest.mark.parametrize("start", ["/ask", None], ids=["input", "command"])
def test_ask_tail_of_a_split_long_question_is_neither_asked_nor_searched(h, start):
    if start:
        h.say(start)
        h.say("я" * 4096)
    else:
        h.say("/ask " + "я" * 4091)

    h.say("хвост")

    h.one(TOO_LONG)
    assert h.api.asked == [] and h.api.searched == []


def test_search_query_short_text_is_unchanged():
    from app.shared.search import search_query

    assert search_query("как варить борщ") == "как варить борщ"


def test_search_query_long_text_drops_filler_words_before_the_cut():
    from app.shared.search import search_query

    assert search_query("как " * 60 + "борщ") == "борщ"
    assert search_query("я" * 300) == "я" * 200


def test_compose_fast_worker_lets_a_model_call_finish_before_a_restart(compose):
    assert compose["services"]["fast-worker"]["stop_grace_period"] == "60s"


def test_api_image_writes_no_access_log():
    assert "--no-access-log" in read("Dockerfile.api").strip().splitlines()[-1]


@pytest.mark.parametrize("maker", ["get_sync_sessionmaker", "get_async_sessionmaker"])
def test_database_errors_do_not_print_query_parameters(maker):
    from app.db import session

    make = getattr(session, maker)
    make.cache_clear()
    try:
        bind = make().kw["bind"]
        assert getattr(bind, "sync_engine", bind).hide_parameters
    finally:
        make.cache_clear()
