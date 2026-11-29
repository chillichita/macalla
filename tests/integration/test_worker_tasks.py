import pytest

from integration.conftest import TG_A, TG_B

ERROR_CODES = ["download_failed", "too_long", "too_large", "audio_failed", "transcribe_failed", "llm_error", "internal_error"]


def result(**kw):
    from app.worker.pipeline import PipelineResult

    base = dict(
        title="Title", author="alice", duration_sec=42, transcript="Привет мир, это транскрипт", language="ru",
        transcript_model="base", summary="Резюме", tags=["python", "ai"], no_speech=False, input_tokens=1200, output_tokens=150,
    )
    base.update(kw)
    return PipelineResult(**base)


# Each call is recorded, then the partial save, the hook and the outcome happen in that order.
class FakeRun:
    def __init__(self, outcome, partial=None, hook=None):
        self.outcome, self.partial, self.hook, self.calls = outcome, partial, hook, []

    def __call__(self, url, existing_tags, on_transcript=None, pace=None, **kw):
        self.calls.append((url, list(existing_tags)))
        if self.partial is not None and on_transcript is not None:
            on_transcript(self.partial)
        if self.hook:
            self.hook()
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def process(monkeypatch, vid, outcome, **kw):
    from app.worker import tasks

    fake = FakeRun(outcome, **kw)
    monkeypatch.setattr(tasks, "run", fake)
    assert tasks.process_video(vid) is None
    return fake


def test_process_video_success_stores_result_and_ai_tags(db, monkeypatch):
    vid = db.video(url="https://www.tiktok.com/@u/video/1")

    fake = process(monkeypatch, vid, result())

    row = db.row(vid)
    assert fake.calls[0][0] == "https://www.tiktok.com/@u/video/1"
    assert (row["status"], row["error_reason"]) == ("done", None)
    assert (row["title"], row["author"], row["duration_sec"]) == ("Title", "alice", 42)
    assert (row["transcript"], row["language"], row["transcript_model"]) == ("Привет мир, это транскрипт", "ru", "base")
    assert row["ai_summary"] == "Резюме"
    assert (row["llm_input_tokens"], row["llm_output_tokens"]) == (1200, 150)
    assert db.links(vid) == [("ai", "ai", False), ("python", "ai", False)]


def test_process_video_creates_tags_for_video_owner_only(db, monkeypatch):
    vid = db.video(TG_A)
    other = db.video(TG_B)
    db.tag(other, "python")

    process(monkeypatch, vid, result(tags=["python"]))

    owner = db.row(vid)["user_id"]
    rows = db.sql("select user_id, name from tags order by user_id")
    assert sorted(rows) == sorted([(owner, "python"), (db.row(other)["user_id"], "python")])
    assert db.links(other) == [("python", "user", False)]


@pytest.mark.parametrize("code", ERROR_CODES)
def test_process_video_pipeline_error_sets_error_status_with_code_only(db, monkeypatch, code):
    from app.worker.pipeline import PipelineError

    vid = db.video()

    process(monkeypatch, vid, PipelineError(code))

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", code)
    assert db.links(vid) == []


def test_process_video_llm_error_keeps_transcript_and_metadata(db, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()

    process(monkeypatch, vid, PipelineError("llm_error"), partial=result(summary=None, tags=[]))

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", "llm_error")
    assert (row["title"], row["author"], row["duration_sec"]) == ("Title", "alice", 42)
    assert (row["transcript"], row["language"], row["transcript_model"]) == ("Привет мир, это транскрипт", "ru", "base")
    assert row["ai_summary"] is None


def test_process_video_unexpected_exception_becomes_internal_error_without_text(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, RuntimeError("secret-token /etc/passwd https://www.tiktok.com/@u/video/1"))

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", "internal_error")


def test_process_video_no_speech_with_description_is_done_flagged_with_summary(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(transcript="", no_speech=True, summary="По описанию", tags=["борщ"]))

    row = db.row(vid)
    assert (row["status"], row["error_reason"], row["transcript"]) == ("done", "no_speech", "")
    assert row["ai_summary"] == "По описанию"
    assert db.links(vid) == [("борщ", "ai", False)]


def test_process_video_no_speech_without_description_is_done_without_summary_or_tags(db, monkeypatch):
    vid = db.video()

    process(monkeypatch, vid, result(transcript="", no_speech=True, summary=None, tags=[]))

    row = db.row(vid)
    assert (row["status"], row["error_reason"], row["transcript"]) == ("done", "no_speech", "")
    assert row["ai_summary"] is None
    assert db.links(vid) == []


@pytest.mark.parametrize("status", ["done", "error"])
def test_process_video_finished_row_is_left_untouched_and_run_not_called(db, monkeypatch, status):
    vid = db.video(status=status, transcript="old", error_reason="llm_error" if status == "error" else None)
    before = db.row(vid)

    fake = process(monkeypatch, vid, result())

    assert fake.calls == []
    assert db.row(vid) == before
    assert db.links(vid) == []


def test_process_video_missing_row_exits_quietly_without_run(db, monkeypatch):
    fake = process(monkeypatch, 987654, result())

    assert fake.calls == []
    assert db.sql("select count(*) from tags")[0][0] == 0


def test_process_video_row_deleted_during_run_exits_quietly_without_tags(db, monkeypatch):
    vid = db.video()

    def delete():
        db.sql("delete from videos where id=:v", v=vid)

    process(monkeypatch, vid, result(), partial=result(summary=None, tags=[]), hook=delete)

    assert db.row(vid) is None
    assert db.sql("select count(*) from tags")[0][0] == 0
    assert db.sql("select count(*) from video_tags")[0][0] == 0


def test_process_video_edited_by_user_gets_summary_and_transcript_but_no_ai_tags(db, monkeypatch):
    vid = db.video(edited_by_user=True)

    process(monkeypatch, vid, result())

    row = db.row(vid)
    assert row["status"] == "done"
    assert row["ai_summary"] == "Резюме" and row["transcript"] == "Привет мир, это транскрипт"
    assert db.links(vid) == []


def test_process_video_keeps_removed_link_removed_and_not_duplicated(db, monkeypatch):
    vid = db.video()
    db.tag(vid, "python", origin="ai", removed=True)

    process(monkeypatch, vid, result(tags=["python", "ai"]))

    assert db.links(vid) == [("ai", "ai", False), ("python", "ai", True)]


def test_process_video_keeps_origin_user_of_existing_link(db, monkeypatch):
    vid = db.video()
    db.tag(vid, "python", origin="user")

    process(monkeypatch, vid, result(tags=["python"]))

    assert db.links(vid) == [("python", "user", False)]


def test_process_video_does_not_exceed_ten_active_tags(db, monkeypatch):
    vid = db.video()
    for i in range(8):
        db.tag(vid, f"mine{i}")

    process(monkeypatch, vid, result(tags=["a1", "a2", "a3", "a4", "a5"]))

    assert db.active(vid) == 10
    assert {n for n, o, r in db.links(vid) if o == "user"} == {f"mine{i}" for i in range(8)}


def test_process_video_adds_no_ai_tag_when_ten_already_active(db, monkeypatch):
    vid = db.video()
    for i in range(10):
        db.tag(vid, f"mine{i}")

    process(monkeypatch, vid, result(tags=["a1"]))

    assert db.active(vid) == 10
    assert all(o == "user" for _, o, _ in db.links(vid))


@pytest.mark.parametrize("initial", ["pending", "processing"])
def test_process_video_moves_pending_or_processing_through_processing_to_done(db, monkeypatch, initial):
    vid = db.video(status=initial)
    seen = []

    process(monkeypatch, vid, result(), hook=lambda: seen.append(db.row(vid)["status"]))

    assert seen == ["processing"]
    assert db.row(vid)["status"] == "done"


@pytest.mark.parametrize("outcome", ["pipeline_error", "unexpected", "no_speech"])
def test_process_video_never_leaves_processing_behind(db, monkeypatch, outcome):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    out = {
        "pipeline_error": PipelineError("download_failed"),
        "unexpected": ValueError("x"),
        "no_speech": result(transcript="", no_speech=True, summary=None, tags=[]),
    }[outcome]

    process(monkeypatch, vid, out)

    assert db.row(vid)["status"] in ("done", "error")


def test_process_video_passes_only_own_active_tags_to_run(db, monkeypatch):
    mine_old = db.video(TG_A, status="done")
    db.tag(mine_old, "mine")
    db.tag(mine_old, "dropped", removed=True)
    theirs = db.video(TG_B, status="done")
    db.tag(theirs, "theirs")
    vid = db.video(TG_A)

    fake = process(monkeypatch, vid, result())

    existing = fake.calls[0][1]
    assert "mine" in existing
    assert "theirs" not in existing and "dropped" not in existing


def test_process_video_passes_at_most_50_existing_tags_most_frequent_first(db, monkeypatch):
    v1, v2, v3 = (db.video(TG_A, status="done") for _ in range(3))
    for v in (v1, v2, v3):
        db.tag(v, "common")
    for i in range(55):
        db.tag(v1, f"rare{i:02d}")
    vid = db.video(TG_A)

    fake = process(monkeypatch, vid, result())

    existing = fake.calls[0][1]
    assert len(existing) <= 50
    assert "common" in existing
