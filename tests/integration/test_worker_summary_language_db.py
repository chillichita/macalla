"""process_video writes the summary in the language of the video's owner and stores the original language."""

import pytest
from unit import test_worker_pipeline as wp
from unit.test_summary_format import MISSING, answer

from integration import test_worker_tasks_c as tasks_c
from integration.conftest import TG_A, TG_B
from integration.test_worker_tasks import result
from integration.test_worker_tasks_b import go

env = wp.env
rd = tasks_c.rd


def choose(db, tg=TG_A, summary=None, interface=None) -> None:
    db.sql("update users set summary_language=:s, language=:l where telegram_id=:t",
           s=summary, l=interface, t=tg)


@pytest.fixture
def passed(monkeypatch):
    """Replace the pipeline and return the summary language it got for each URL."""
    from app.worker import tasks

    seen = {}

    def run(url, existing_tags, on_transcript=None, pace=None, **kw):
        seen[url] = kw.get("summary_language")
        return result()

    monkeypatch.setattr(tasks, "run", run)
    return seen


@pytest.mark.parametrize("summary,interface", [("ru", "uk"), ("uk", "ru"), ("uk", None), ("ru", "ru")])
def test_process_video_passes_the_summary_language_not_the_interface_one(db, rd, passed, summary, interface):
    vid = db.video()
    choose(db, summary=summary, interface=interface)

    go(vid)

    assert passed == {db.row(vid)["url"]: summary}


def test_process_video_passes_each_owner_their_own_summary_language(db, rd, passed):
    mine, theirs = db.video(TG_A), db.video(TG_B)
    choose(db, TG_A, summary="ru")
    choose(db, TG_B, summary="uk")

    go(theirs)
    go(mine)

    assert passed == {db.row(mine)["url"]: "ru", db.row(theirs)["url"]: "uk"}


@pytest.mark.parametrize(
    "summary,prefix",
    [(None, "За мовленням і описом: "), ("uk", "За мовленням і описом: "), ("ru", "По речи и описанию: ")],
    ids=["empty_reads_as_uk", "uk", "ru"],
)
def test_process_video_stores_the_summary_with_the_label_of_the_chosen_language(db, rd, env, summary, prefix):
    env.llm_content = [answer(summary="Борщ.", points=[])]
    vid = db.video()
    choose(db, summary=summary)

    go(vid)

    row = db.row(vid)
    assert (row["status"], row["ai_summary"]) == ("done", prefix + "Борщ.")


def test_process_video_with_an_empty_setting_asks_the_model_for_ukrainian(db, rd, env):
    env.llm_content = [answer()]
    vid = db.video()
    choose(db, summary=None, interface="ru")

    go(vid)

    (call,) = env.llm_calls
    text = (wp.system_prompt(call) + wp.user_prompt(call)).lower()
    assert any(word in text for word in ("украинск", "українськ", "ukrainian"))


def test_process_video_stores_the_original_language_beside_the_recognized_one(db, rd, env):
    env.llm_content = [answer(original_language="en")]
    vid = db.video()
    choose(db, summary="uk")

    go(vid)

    row = db.row(vid)
    assert (row["status"], row["language"], row["original_language"]) == ("done", "ru", "en")


@pytest.mark.parametrize(
    "value", [MISSING, "english", "eng", "e", "", "  ", "e1", "--", None, 42, ["en"]],
    ids=["missing", "word", "three", "one", "empty", "blank", "digit", "signs", "null", "number", "list"],
)
def test_process_video_stores_nothing_for_a_value_that_is_not_a_two_letter_code(db, rd, env, value):
    env.llm_content = [answer(original_language=value)]
    vid = db.video()

    go(vid)

    row = db.row(vid)
    assert (row["status"], row["original_language"]) == ("done", None)


def test_process_video_never_stores_an_upper_case_code_as_it_came(db, rd, env):
    env.llm_content = [answer(original_language="EN")]
    vid = db.video()

    go(vid)

    row = db.row(vid)
    assert row["status"] == "done" and row["original_language"] in ("en", None)


def test_process_video_original_language_changes_only_the_processed_video(db, rd, env):
    other = db.video(TG_B, url_hash="a" * 64)
    mine = db.video(TG_A, url_hash="a" * 64)
    env.llm_content = [answer(original_language="pl")]

    go(mine)

    assert db.row(mine)["original_language"] == "pl"
    assert (db.row(other)["original_language"], db.row(other)["status"]) == (None, "pending")
