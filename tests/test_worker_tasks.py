"""Step 1.4-A process_video (app/worker/tasks.py) against a real Postgres. pipeline.run is replaced by a fake."""
import hashlib
import itertools

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.docker

ERROR_CODES = ["download_failed", "too_long", "too_large", "audio_failed", "transcribe_failed", "llm_error", "internal_error"]
TG_A, TG_B = 111, 222
_n = itertools.count(1)


class Db:
    def __init__(self, eng):
        self.eng = eng

    def sql(self, q, **p):
        with self.eng.begin() as c:
            r = c.execute(text(q), p)
            return [tuple(x) for x in r.fetchall()] if r.returns_rows else None

    def row(self, vid):
        with self.eng.begin() as c:
            m = c.execute(text("select * from videos where id=:v"), {"v": vid}).mappings().first()
            return dict(m) if m else None

    def user(self, tg):
        self.sql("insert into users(telegram_id) values (:t) on conflict (telegram_id) do nothing", t=tg)
        return self.sql("select id from users where telegram_id=:t", t=tg)[0][0]

    def video(self, tg=TG_A, status="pending", **cols):
        n = next(_n)
        cols.setdefault("url_hash", hashlib.sha256(f"w{n}".encode()).hexdigest())
        cols.setdefault("url", f"https://www.tiktok.com/@u/video/{7300000000000000000 + n}")
        cols["user_id"], cols["status"] = self.user(tg), status
        names, vals = ", ".join(cols), ", ".join(f":{k}" for k in cols)
        return self.sql(f"insert into videos({names}) values ({vals}) returning id", **cols)[0][0]

    def tag(self, vid, name, origin="user", removed=False):
        uid = self.sql("select user_id from videos where id=:v", v=vid)[0][0]
        self.sql("insert into tags(user_id,name) values (:u,:n) on conflict (user_id,name) do nothing", u=uid, n=name)
        tid = self.sql("select id from tags where user_id=:u and name=:n", u=uid, n=name)[0][0]
        self.sql(
            "insert into video_tags(video_id,tag_id,origin,removed) values (:v,:t,:o,:r)", v=vid, t=tid, o=origin, r=removed
        )

    def links(self, vid):
        return self.sql(
            "select t.name, vt.origin, vt.removed from video_tags vt join tags t on t.id=vt.tag_id "
            "where vt.video_id=:v order by t.name",
            v=vid,
        )

    def active(self, vid):
        return self.sql("select count(*) from video_tags where video_id=:v and not removed", v=vid)[0][0]


@pytest.fixture
def db(api_dburl, monkeypatch):
    """Throwaway migrated database; get_sync_sessionmaker (cached) is rebuilt on top of it."""
    from sqlalchemy import create_engine

    from app.config import settings
    from app.db.session import get_sync_sessionmaker

    monkeypatch.setattr(settings, "db_url", api_dburl.render_as_string(hide_password=False))
    get_sync_sessionmaker.cache_clear()
    eng = create_engine(api_dburl.update_query_dict({"connect_timeout": "2"}))
    d = Db(eng)
    d.sql("TRUNCATE users CASCADE")
    yield d
    d.sql("TRUNCATE users CASCADE")
    eng.dispose()
    get_sync_sessionmaker.cache_clear()


def result(**kw):
    from app.worker.pipeline import PipelineResult

    base = dict(
        title="Title", author="alice", duration_sec=42, transcript="Привет мир, это транскрипт", language="ru",
        transcript_model="base", summary="Резюме", tags=["python", "ai"], no_speech=False, input_tokens=1200, output_tokens=150,
    )
    base.update(kw)
    return PipelineResult(**base)


class FakeRun:
    """Stands in for pipeline.run as imported into app.worker.tasks. Order: record, partial save, hook, outcome."""

    def __init__(self, outcome, partial=None, hook=None):
        self.outcome, self.partial, self.hook, self.calls = outcome, partial, hook, []

    def __call__(self, url, existing_tags, on_transcript=None, pace=None):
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


# ---------------------------------------------------------------- W1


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
    db.tag(other, "python")  # same name, other user

    process(monkeypatch, vid, result(tags=["python"]))

    owner = db.row(vid)["user_id"]
    rows = db.sql("select user_id, name from tags order by user_id")
    assert sorted(rows) == sorted([(owner, "python"), (db.row(other)["user_id"], "python")])
    assert db.links(other) == [("python", "user", False)]


# ---------------------------------------------------------------- W2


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


# ---------------------------------------------------------------- W3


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


# ---------------------------------------------------------------- W4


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


# ---------------------------------------------------------------- W5


def test_process_video_edited_by_user_gets_summary_and_transcript_but_no_ai_tags(db, monkeypatch):
    vid = db.video(edited_by_user=True)

    process(monkeypatch, vid, result())

    row = db.row(vid)
    assert row["status"] == "done"
    assert row["ai_summary"] == "Резюме" and row["transcript"] == "Привет мир, это транскрипт"
    assert db.links(vid) == []


# ---------------------------------------------------------------- W6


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


# ---------------------------------------------------------------- W7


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


# ---------------------------------------------------------------- W8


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
