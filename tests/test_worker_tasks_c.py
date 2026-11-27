"""Step 1.4-C events published by process_video and the '5 links, one broken' acceptance, against a real Postgres.
run, get_current_job and Redis are fakes (FakeStreamRedis records xadd)."""
import pytest
from redis.lock import Lock

from redis_support import FakeStreamRedis
from test_worker_tasks import TG_A, TG_B, Db, db, result  # noqa: F401  (db is a fixture)
from test_worker_tasks_b import go, lock_for, start

pytestmark = pytest.mark.docker


@pytest.fixture
def rd(monkeypatch):
    for attr in ("lua_release", "lua_extend", "lua_reacquire"):
        monkeypatch.setattr(Lock, attr, None)
    from app.worker import infra, tasks

    r = FakeStreamRedis()
    monkeypatch.setattr(infra, "get_redis", lambda: r)
    monkeypatch.setattr(tasks, "get_redis", lambda: r, raising=False)
    return r


def events(rd):
    return [f for _, f, _ in rd.xadds]


# ---------------------------------------------------------------- E1-E3


def test_process_video_success_publishes_one_done_event(db, rd, monkeypatch):
    vid = db.video(TG_A)
    start(monkeypatch, result(), retries_left=2)

    go(vid)

    row = db.row(vid)
    assert events(rd) == [
        {
            "schema_version": "1", "event": "video_finished", "video_id": str(vid), "user_id": str(row["user_id"]),
            "telegram_id": str(TG_A), "status": "done", "error_reason": "",
        }
    ]


def test_process_video_event_carries_telegram_id_of_the_owner(db, rd, monkeypatch):
    db.video(TG_A)
    vid = db.video(TG_B)
    start(monkeypatch, result(), retries_left=2)

    go(vid)

    assert events(rd)[0]["telegram_id"] == str(TG_B)


def test_process_video_no_speech_publishes_done_with_reason(db, rd, monkeypatch):
    vid = db.video()
    start(monkeypatch, result(no_speech=True, transcript="", summary=None, tags=[]), retries_left=2)

    go(vid)

    (e,) = events(rd)
    assert (e["status"], e["error_reason"]) == ("done", "no_speech")


@pytest.mark.parametrize("retries_left", [0, None])
def test_process_video_final_error_publishes_error_event(db, rd, monkeypatch, retries_left):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError("download_failed"), retries_left=retries_left)

    go(vid)

    (e,) = events(rd)
    assert (e["status"], e["error_reason"], e["video_id"]) == ("error", "download_failed", str(vid))


def test_process_video_permanent_error_with_retries_left_publishes_error_event(db, rd, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError("too_long"), retries_left=2)

    go(vid)

    (e,) = events(rd)
    assert (e["status"], e["error_reason"]) == ("error", "too_long")


# ---------------------------------------------------------------- E4


def test_process_video_transient_error_with_retries_left_publishes_nothing(db, rd, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError("download_failed"), retries_left=2)

    with pytest.raises(PipelineError):
        go(vid)

    assert rd.xadds == []


# ---------------------------------------------------------------- E5


def test_process_video_lock_held_publishes_nothing(db, rd, monkeypatch):
    vid = db.video()
    assert lock_for(rd, db, vid).acquire() is True
    start(monkeypatch, result(), retries_left=0)

    go(vid)

    assert rd.xadds == []


def test_process_video_missing_row_publishes_nothing(db, rd, monkeypatch):
    start(monkeypatch, result(), retries_left=2)

    go(987654)

    assert rd.xadds == []


@pytest.mark.parametrize("status", ["done", "error"])
def test_process_video_duplicate_job_for_finished_row_publishes_nothing(db, rd, monkeypatch, status):
    vid = db.video(status=status)
    fake = start(monkeypatch, result(), retries_left=2)

    go(vid)

    assert fake.calls == [] and rd.xadds == []


# ---------------------------------------------------------------- E6


def test_process_video_xadd_failure_does_not_raise_and_status_is_saved(db, rd, monkeypatch):
    import redis.exceptions

    vid = db.video()
    rd.xadd_error = redis.exceptions.ConnectionError("events-secret-host:6379 refused")
    start(monkeypatch, result(), retries_left=2)

    assert go(vid) is None

    assert db.row(vid)["status"] == "done"


def test_process_video_xadd_failure_still_releases_lock(db, rd, monkeypatch):
    vid = db.video()
    rd.xadd_error = RuntimeError("boom")
    start(monkeypatch, result(), retries_left=2)

    go(vid)

    assert lock_for(rd, db, vid).acquire() is True


# ---------------------------------------------------------------- E7


def test_process_video_event_is_published_after_commit(db, rd, monkeypatch):
    vid = db.video()
    seen = []
    rd.before_xadd = lambda: seen.append(db.row(vid)["status"])  # separate connection: sees only committed data
    start(monkeypatch, result(), retries_left=2)

    go(vid)

    assert seen == ["done"]


def test_process_video_error_event_is_published_after_commit(db, rd, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    seen = []
    rd.before_xadd = lambda: seen.append((db.row(vid)["status"], db.row(vid)["error_reason"]))
    start(monkeypatch, PipelineError("download_failed"), retries_left=0)

    go(vid)

    assert seen == [("error", "download_failed")]


# ---------------------------------------------------------------- ACC


def test_five_links_one_broken_four_done_one_error_five_events_locks_released(db, rd, monkeypatch):
    from app.worker import tasks
    from app.worker.pipeline import PipelineError

    ids = [db.video() for _ in range(5)]
    broken = ids[2]
    urls = {i: db.row(i)["url"] for i in ids}

    def run(url, existing_tags, on_transcript=None, pace=None):
        if url == urls[broken]:
            raise PipelineError("download_failed")
        return result(transcript=f"t {url}")

    start(monkeypatch, None, retries_left=0)
    monkeypatch.setattr(tasks, "run", run)

    for i in ids:
        go(i)

    rows = {i: db.row(i) for i in ids}
    assert [r["status"] for i, r in rows.items() if i != broken] == ["done"] * 4
    assert (rows[broken]["status"], rows[broken]["error_reason"]) == ("error", "download_failed")
    assert all(rows[i]["transcript"] == f"t {urls[i]}" for i in ids if i != broken)
    ev = events(rd)
    assert sorted(e["video_id"] for e in ev) == sorted(str(i) for i in ids)
    assert sorted(e["status"] for e in ev) == ["done"] * 4 + ["error"]
    assert all(lock_for(rd, db, i).acquire() is True for i in ids)
