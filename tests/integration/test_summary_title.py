"""process_video stores the short title and the unclear speech code, and the event carries that code."""

import pytest
from unit import test_worker_pipeline as wp
from unit.test_summary_format import answer

from integration import test_worker_tasks_c as tasks_c
from integration.conftest import TG_A, TG_B
from integration.test_worker_tasks import process, result
from integration.test_worker_tasks_b import go, start

env = wp.env
rd = tasks_c.rd

AI = "Борщ по-домашнему"


def test_process_video_stores_the_ai_title_beside_the_original_title(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(ai_title=AI, speech_unclear=False))

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("done", None)
    assert (row["title"], row["ai_title"]) == ("Title", AI)


def test_process_video_without_ai_title_stores_null(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(ai_title=None, speech_unclear=False))

    row = db.row(vid)
    assert row["status"] == "done" and row["ai_title"] is None


def test_process_video_ai_title_changes_only_the_row_of_its_owner(db, monkeypatch):
    other = db.video(TG_B, url_hash="a" * 64)
    mine = db.video(TG_A, url_hash="a" * 64)

    process(monkeypatch, mine, result(ai_title=AI, speech_unclear=False))

    assert db.row(mine)["ai_title"] == AI
    assert (db.row(other)["ai_title"], db.row(other)["status"]) == (None, "pending")


def test_process_video_edited_by_user_still_gets_the_ai_title(db, monkeypatch):
    vid = db.video(edited_by_user=True)

    process(monkeypatch, vid, result(ai_title=AI, speech_unclear=False))

    assert db.row(vid)["ai_title"] == AI


def test_process_video_unclear_speech_is_done_with_its_code(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(speech_unclear=True, ai_title=AI, summary="По описанию: о борще.", tags=["борщ"]))

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("done", "unclear_speech")
    assert row["ai_summary"] == "По описанию: о борще."
    assert row["transcript"] == "Привет мир, это транскрипт"
    assert db.links(vid) == [("борщ", "ai", False)]


def test_process_video_unclear_speech_without_summary_keeps_the_tags(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(speech_unclear=True, ai_title=None, summary=None, tags=["борщ"]))

    row = db.row(vid)
    assert (row["status"], row["error_reason"], row["ai_summary"]) == ("done", "unclear_speech", None)
    assert db.links(vid) == [("борщ", "ai", False)]


def test_process_video_no_speech_wins_over_unclear_speech(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(no_speech=True, transcript="", speech_unclear=True, ai_title=None))

    assert db.row(vid)["error_reason"] == "no_speech"


@pytest.mark.parametrize(
    "flags,code",
    [
        ({"speech_unclear": True}, "unclear_speech"),
        ({"speech_unclear": True, "no_speech": True, "transcript": ""}, "no_speech"),
        ({"speech_unclear": False}, ""),
    ],
    ids=["unclear", "no_speech_wins", "clear"],
)
def test_process_video_event_carries_the_stored_code(db, rd, monkeypatch, flags, code):
    vid = db.video()
    start(monkeypatch, result(ai_title=None, **flags), retries_left=2)

    go(vid)

    (e,) = tasks_c.events(rd)
    assert (e["status"], e["error_reason"]) == ("done", code)
    assert (db.row(vid)["error_reason"] or "") == code


def test_process_video_with_model_answer_stores_the_built_summary_and_title(db, rd, env):
    env.llm_content = [answer(points=["Свёклу запечь", "Добавить уксус"])]
    vid = db.video()
    db.sql("update users set summary_language='ru'")

    go(vid)

    row = db.row(vid)
    assert (row["status"], row["error_reason"], row["ai_title"]) == ("done", None, AI)
    assert row["ai_summary"] == "По речи и описанию: Как сварить борщ.\n• Свёклу запечь\n• Добавить уксус"


def test_process_video_with_unclear_speech_answer_stores_the_description_summary_and_code(db, rd, env):
    env.llm_content = [answer(speech_unclear=True)]
    vid = db.video()
    db.sql("update users set summary_language='ru'")

    go(vid)

    row = db.row(vid)
    assert (row["status"], row["error_reason"], row["ai_title"]) == ("done", "unclear_speech", AI)
    assert row["ai_summary"] == "По описанию: Как сварить борщ."
    (e,) = tasks_c.events(rd)
    assert e["error_reason"] == "unclear_speech"
