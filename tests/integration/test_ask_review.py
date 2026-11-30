"""Asking the archive: tokens of unusable replies, both titles, glued numbers and a question still being answered."""

import pytest

from app.config import settings
from integration.test_api_ask import ask, code, seed_question, use_ask_queue
from integration.test_worker_ask import (
    add_question,
    answer,
    answer_failing,
    done_video,
    install_llm,
    row,
)
from integration.test_worker_ask_data import (
    ONE,
    ROOM_FOR_ONE,
    TWO,
    asked,
    marked,
    sized,
)


@pytest.fixture
def llm(monkeypatch):
    return install_llm(monkeypatch)


def test_answer_question_unusable_reply_still_saves_the_tokens(db, llm):
    done_video(db, ONE)
    llm.content = []
    qid = add_question(db)

    answer_failing(qid)

    r = row(db, qid)
    assert (r["status"], r["input_tokens"], r["output_tokens"]) == ("error", 5000, 120)


def test_answer_question_removes_a_foreign_number_glued_to_a_word(db, llm):
    done_video(db, ONE)
    llm.replies(answer=f"Смотрите #{ONE}, а не #999й.", video_ids=[ONE])
    qid = add_question(db)

    answer(qid)

    assert "999" not in row(db, qid)["answer"]


def test_answer_question_sends_the_original_and_the_short_title(db, llm):
    done_video(db, ONE, title="#fyp #food", ai_title="Рецепт борща")

    prompt, _ = asked(db, llm)

    assert "#fyp #food" in prompt and "Рецепт борща" in prompt


def test_answer_question_over_budget_matches_a_word_in_the_short_title(db, llm, monkeypatch):
    monkeypatch.setattr(settings, "ask_max_input_chars", ROOM_FOR_ONE)
    sized(db, ONE, 1, title="#fyp", ai_title="паста")
    sized(db, TWO, 2)

    prompt, _ = asked(db, llm, "паста")

    assert marked(prompt) == [ONE]


def test_ask_while_a_slow_question_is_still_being_answered_is_refused(api):
    use_ask_queue(api)
    api.seed_video()
    seed_question(api, status="pending", age=90)

    r = ask(api)

    assert r.status_code == 409 and code(r) == "question_pending", r.text
