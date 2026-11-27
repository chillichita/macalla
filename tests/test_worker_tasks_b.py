"""Step 1.4-B process_video (retry branch, lock, pacing) and enqueue policy in the API, against a real Postgres.
pipeline.run, get_redis and get_current_job are replaced on app.worker.tasks; Redis is an in-memory fake."""
import threading
from types import SimpleNamespace

import pytest
import redis.exceptions
from redis.lock import Lock

from redis_support import FakeLockRedis
from test_worker_pipeline import env, tool_block  # noqa: F401  (env is a fixture: real pipeline.run on fakes)
from test_worker_tasks import TG_A, TG_B, Db, db, result  # noqa: F401  (db is a fixture)

pytestmark = pytest.mark.docker

TRANSIENT = ["download_failed", "transcribe_failed", "llm_error"]
PERMANENT = ["too_long", "too_large", "audio_failed", "internal_error"]


class FakeRun:
    def __init__(self, outcome, partial=None):
        self.outcome, self.partial, self.calls, self.pace = outcome, partial, [], None

    def __call__(self, url, existing_tags, on_transcript=None, pace=None):
        self.calls.append(url)
        self.pace = pace
        if self.partial is not None and on_transcript is not None:
            on_transcript(self.partial)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


@pytest.fixture
def rd(monkeypatch):
    for attr in ("lua_release", "lua_extend", "lua_reacquire"):
        monkeypatch.setattr(Lock, attr, None)
    from app.worker import infra, tasks

    r = FakeLockRedis()
    monkeypatch.setattr(infra, "get_redis", lambda: r)
    monkeypatch.setattr(tasks, "get_redis", lambda: r, raising=False)
    return r


def start(monkeypatch, outcome, retries_left=None, **kw):
    """retries_left=None -> no RQ context (get_current_job() is None)."""
    from app.worker import tasks

    fake = FakeRun(outcome, **kw)
    job = None if retries_left is None else SimpleNamespace(retries_left=retries_left)
    monkeypatch.setattr(tasks, "run", fake)
    monkeypatch.setattr(tasks, "get_current_job", lambda *a, **k: job)
    return fake


def go(vid):
    from app.worker import tasks

    return tasks.process_video(vid)


def owner_hash(db, vid):
    row = db.row(vid)
    return row["user_id"], row["url_hash"]


def lock_for(rd, db, vid):
    from app.worker.infra import video_lock

    return video_lock(rd, *owner_hash(db, vid))


# ---------------------------------------------------------------- W1


@pytest.mark.parametrize("code", TRANSIENT)
def test_process_video_transient_error_with_retries_left_raises_and_stays_processing(db, rd, monkeypatch, code):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError(code), retries_left=2)

    with pytest.raises(PipelineError):
        go(vid)

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("processing", None)


def test_process_video_llm_error_with_retries_left_keeps_saved_transcript(db, rd, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError("llm_error"), retries_left=2, partial=result(summary=None, tags=[]))

    with pytest.raises(PipelineError):
        go(vid)

    row = db.row(vid)
    assert row["status"] == "processing" and row["transcript"] == "Привет мир, это транскрипт"


# ---------------------------------------------------------------- W2


@pytest.mark.parametrize("code", TRANSIENT)
def test_process_video_transient_error_on_last_retry_sets_error_without_exception(db, rd, monkeypatch, code):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError(code), retries_left=0)

    assert go(vid) is None

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", code)


@pytest.mark.parametrize("code", TRANSIENT)
def test_process_video_transient_error_without_rq_context_is_final(db, rd, monkeypatch, code):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError(code), retries_left=None)

    assert go(vid) is None

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", code)


# ---------------------------------------------------------------- W3


@pytest.mark.parametrize("code", PERMANENT)
def test_process_video_permanent_error_fails_at_once_even_with_retries_left(db, rd, monkeypatch, code):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError(code), retries_left=2)

    assert go(vid) is None

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", code)


def test_process_video_job_timeout_is_final_with_its_own_code(db, rd, monkeypatch):
    from rq.timeouts import JobTimeoutException

    vid = db.video()
    start(monkeypatch, JobTimeoutException("job timeout"), retries_left=2)

    assert go(vid) is None

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", "timeout")


# ---------------------------------------------------------------- W4


def test_process_video_lock_held_with_retries_left_raises_so_rq_tries_again(db, rd, monkeypatch):
    vid = db.video()
    assert lock_for(rd, db, vid).acquire() is True
    fake = start(monkeypatch, result(), retries_left=2)
    before = db.row(vid)

    with pytest.raises(redis.exceptions.LockError):
        go(vid)

    assert fake.calls == []
    assert db.row(vid) == before and before["status"] == "pending"


@pytest.mark.parametrize("retries_left", [0, None])
def test_process_video_lock_held_without_retries_exits_without_run_and_row_unchanged(db, rd, monkeypatch, retries_left):
    vid = db.video()
    held = lock_for(rd, db, vid)
    assert held.acquire() is True
    fake = start(monkeypatch, result(), retries_left=retries_left)
    before = db.row(vid)

    assert go(vid) is None

    assert fake.calls == []
    assert db.row(vid) == before and before["status"] == "pending"


def test_process_video_releases_lock_after_success(db, rd, monkeypatch):
    vid = db.video()
    start(monkeypatch, result(), retries_left=2)

    go(vid)

    assert lock_for(rd, db, vid).acquire() is True


def test_process_video_releases_lock_after_final_error(db, rd, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError("too_long"), retries_left=2)

    go(vid)

    assert lock_for(rd, db, vid).acquire() is True


def test_process_video_releases_lock_when_exception_propagates_and_next_run_can_start(db, rd, monkeypatch):
    from app.worker.pipeline import PipelineError

    vid = db.video()
    start(monkeypatch, PipelineError("download_failed"), retries_left=2)
    with pytest.raises(PipelineError):
        go(vid)
    fake = start(monkeypatch, result(), retries_left=1)

    go(vid)

    assert len(fake.calls) == 1
    assert db.row(vid)["status"] == "done"


def test_process_video_takes_lock_before_run(db, rd, monkeypatch):
    vid = db.video()
    fake = start(monkeypatch, result(), retries_left=2)
    seen = []
    orig = fake.__call__

    def spy(url, existing_tags, on_transcript=None, pace=None):
        seen.append(list(rd.data))
        return orig(url, existing_tags, on_transcript=on_transcript, pace=pace)

    from app.worker import tasks

    monkeypatch.setattr(tasks, "run", spy)

    go(vid)

    uid, h = owner_hash(db, vid)
    assert f"macalla:lock:{uid}:{h}" in seen[0]


@pytest.mark.parametrize("outcome", ["done", "raises"])
def test_process_video_renews_lock_while_working_and_stops_after(db, rd, monkeypatch, outcome):
    from app.worker import tasks
    from app.worker.pipeline import PipelineError

    monkeypatch.setattr(tasks, "LOCK_RENEW_SEC", 0.01, raising=False)
    threads, renewed, waited, real = [], threading.Event(), [], Lock.reacquire

    def spy(lock):
        threads.append(threading.current_thread())
        if len(threads) == 1:
            raise redis.exceptions.ConnectionError("blip")  # one failed renewal must not end the heartbeat
        real(lock)  # raises if this thread cannot see the token
        renewed.set()

    def run(url, existing_tags, on_transcript=None, pace=None):
        waited.append(renewed.wait(2))
        if outcome == "raises":
            raise PipelineError("download_failed")
        return result()

    monkeypatch.setattr(Lock, "reacquire", spy)
    vid = db.video()
    start(monkeypatch, None, retries_left=2)
    monkeypatch.setattr(tasks, "run", run)

    if outcome == "raises":
        with pytest.raises(PipelineError):
            go(vid)
    else:
        go(vid)

    assert waited == [True], "lock was not renewed during the job"
    assert threads[-1] is not threading.current_thread() and not threads[-1].is_alive()


def test_process_video_summary_of_5000_chars_is_done_and_cut_to_2000(db, rd, env, monkeypatch):  # noqa: F811
    env.llm_content = [tool_block("x" * 5000)]
    vid = db.video()

    go(vid)  # real pipeline.run: subprocess, whisper and anthropic are faked by env

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("done", None)
    assert row["ai_summary"] == "x" * 2000


# ---------------------------------------------------------------- W5


def test_process_video_passes_pace_to_run_and_pacing_runs_once(db, rd, monkeypatch):
    vid = db.video()
    fake = start(monkeypatch, result(), retries_left=2)
    orig = fake.__call__

    def calling(url, existing_tags, on_transcript=None, pace=None):
        assert callable(pace)
        pace()  # what pipeline.run does once before fetch_info
        return orig(url, existing_tags, on_transcript=on_transcript, pace=pace)

    from app.worker import tasks

    monkeypatch.setattr(tasks, "run", calling)

    go(vid)

    assert [c for c in rd.set_calls if c[0] == "macalla:pace"].__len__() == 1


def test_process_video_does_not_pace_by_itself_when_run_ignores_pace(db, rd, monkeypatch):
    vid = db.video()
    fake = start(monkeypatch, result(), retries_left=2)

    go(vid)

    assert callable(fake.pace)
    assert [c for c in rd.set_calls if c[0] == "macalla:pace"] == []


# ---------------------------------------------------------------- W6


def test_process_video_redis_down_on_lock_raises_and_row_stays_pending(db, rd, monkeypatch):
    vid = db.video()
    fake = start(monkeypatch, result(), retries_left=2)
    rd.down = True

    with pytest.raises(redis.exceptions.RedisError):
        go(vid)

    assert fake.calls == []
    assert db.row(vid)["status"] == "pending"


# ---------------------------------------------------------------- W7


def test_process_video_missing_row_exits_quietly_without_run(db, rd, monkeypatch):
    fake = start(monkeypatch, result(), retries_left=2)

    assert go(987654) is None

    assert fake.calls == []


def test_process_video_lock_key_includes_owner_and_other_user_with_same_hash_is_not_blocked(db, rd, monkeypatch):
    shared = "f" * 64
    mine = db.video(TG_A, url_hash=shared)
    theirs = db.video(TG_B, url_hash=shared)
    held = lock_for(rd, db, theirs)
    assert held.acquire() is True
    fake = start(monkeypatch, result(), retries_left=2)

    go(mine)

    assert len(fake.calls) == 1 and db.row(mine)["status"] == "done"
    assert db.row(theirs)["status"] == "pending"
    uid = db.row(mine)["user_id"]
    assert f"macalla:lock:{uid}:{shared}" in {c[0] for c in rd.set_calls}


# ---------------------------------------------------------------- B2 (API enqueue policy; needs the api fixture, hence docker)


def _policy(kw):
    from rq import Retry

    from app.config import settings

    assert kw["job_timeout"] == settings.job_timeout
    assert isinstance(kw["retry"], Retry) and kw["retry"].max == 3 and kw["retry"].intervals == [30, 120, 480]


def test_post_link_new_video_enqueues_with_timeout_and_retry(api):
    from api_support import FULL

    api.post_link(FULL)

    _policy(api.queue.jobs[0][2])


def test_post_link_requeue_of_error_video_enqueues_with_timeout_and_retry(api):
    from api_support import FULL

    first = api.post_link(FULL).json()
    api.sql("update videos set status='error', error_reason='boom' where id=:i", i=first["id"])

    api.post_link(FULL)

    assert len(api.queue.jobs) == 2
    _policy(api.queue.jobs[1][2])


def test_retry_endpoint_enqueues_with_timeout_and_retry(api):
    v = api.seed_video(status="error", error_reason="boom")

    api.request("POST", f"/api/videos/{v}/retry")

    _policy(api.queue.jobs[0][2])
