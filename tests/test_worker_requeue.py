"""Step 1.4-C requeue_stale against a real Postgres; the queue is a fake that records enqueue calls."""
import pytest

from api_support import FakeQueue
from test_worker_tasks import TG_A, TG_B, Db, db  # noqa: F401  (db is a fixture)

pytestmark = pytest.mark.docker

OLD = "3 hours"  # > stale_after (default 5080 s)
YOUNG = "1 minute"


class FakeCounter:
    """INCR and EXPIRE of the requeue counter; `on_incr` runs between the pick and the error update."""

    def __init__(self):
        self.data, self.ttl, self.on_incr = {}, {}, None

    def incr(self, name):
        if self.on_incr:
            self.on_incr()
        self.data[name] = self.data.get(name, 0) + 1
        return self.data[name]

    def expire(self, name, seconds):
        self.ttl[name] = seconds


@pytest.fixture(autouse=True)
def counter(monkeypatch):
    from app.worker import requeue as module

    r = FakeCounter()
    monkeypatch.setattr(module, "get_redis", lambda: r)
    return r


def aged(db, vid, interval):
    db.sql("update videos set updated_at = now() - cast(:i as interval) where id=:v", i=interval, v=vid)


def seed(db, status, age, tg=TG_A):
    vid = db.video(tg, status=status)
    aged(db, vid, age)
    return vid


def requeue(q=None):
    from app.worker.requeue import requeue_stale

    q = q or FakeQueue()
    return requeue_stale(q), q


def queued_ids(q):
    return sorted(args[0] for _, args, _ in q.jobs)


# ---------------------------------------------------------------- R1


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_requeue_stale_old_active_row_is_enqueued_once_with_policy(db, status):
    from rq import Retry

    vid = seed(db, status, OLD)

    n, q = requeue()

    assert n == 1 and len(q.jobs) == 1
    func, args, kw = q.jobs[0]
    assert args == (vid,)
    from app.config import settings

    assert kw["job_timeout"] == settings.job_timeout
    assert isinstance(kw["retry"], Retry) and kw["retry"].intervals == [30, 120, 480]


def test_requeue_stale_enqueues_same_job_function_as_other_enqueues(db):
    a, b = seed(db, "pending", OLD), seed(db, "processing", OLD)

    _, q = requeue()

    assert queued_ids(q) == sorted([a, b])
    assert q.jobs[0][0] == q.jobs[1][0]


# ---------------------------------------------------------------- R2


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_requeue_stale_young_row_is_not_enqueued(db, status):
    seed(db, status, YOUNG)

    n, q = requeue()

    assert n == 0 and q.jobs == []


# ---------------------------------------------------------------- R3


@pytest.mark.parametrize("status", ["done", "error"])
def test_requeue_stale_finished_row_is_never_enqueued(db, status):
    seed(db, status, "30 days")

    n, q = requeue()

    assert n == 0 and q.jobs == []


# ---------------------------------------------------------------- R4


def test_requeue_stale_second_call_enqueues_nothing(db):
    seed(db, "pending", OLD)
    requeue()

    n, q = requeue()

    assert n == 0 and q.jobs == []


def test_requeue_stale_changes_only_updated_at(db):
    vid = seed(db, "processing", OLD)
    before = db.row(vid)

    requeue()

    after = db.row(vid)
    assert after["updated_at"] > before["updated_at"]
    before.pop("updated_at"), after.pop("updated_at")
    assert after == before and after["status"] == "processing"


# ---------------------------------------------------------------- R5


def test_requeue_stale_enqueue_failure_for_one_row_does_not_stop_others(db):
    ids = [seed(db, "pending", OLD) for _ in range(3)]

    class Flaky(FakeQueue):
        def enqueue(self, func, *args, **kw):
            if args[0] == ids[1]:
                raise RuntimeError("boom")
            return super().enqueue(func, *args, **kw)

    n, q = requeue(Flaky())

    assert n == 2
    assert queued_ids(q) == sorted([ids[0], ids[2]])


def test_requeue_stale_all_enqueues_failing_returns_zero_without_raising(db):
    seed(db, "pending", OLD)
    q = FakeQueue()
    q.fail = True

    n, _ = requeue(q)

    assert n == 0


# ---------------------------------------------------------------- R6


def test_requeue_stale_handles_rows_of_all_users_and_passes_only_video_id(db):
    a, b = seed(db, "pending", OLD, TG_A), seed(db, "pending", OLD, TG_B)

    n, q = requeue()

    assert n == 2 and queued_ids(q) == sorted([a, b])
    assert all(len(args) == 1 for _, args, _ in q.jobs)


# ---------------------------------------------------------------- audit B2: a video that keeps killing the worker


def test_requeue_stale_processing_row_returned_twice_becomes_error_and_is_not_enqueued(db, counter):
    vid = seed(db, "processing", OLD)
    for _ in range(2):
        n, q = requeue()
        assert n == 1 and queued_ids(q) == [vid]
        aged(db, vid, OLD)

    n, q = requeue()

    assert n == 0 and q.jobs == []
    row = db.row(vid)
    assert (row["status"], row["error_reason"], row["notified_at"]) == ("error", "internal_error", None)
    assert counter.ttl == {f"macalla:requeue:{vid}": 86400}


def test_requeue_stale_pending_row_is_always_enqueued(db, counter):
    vid = seed(db, "pending", OLD)
    for _ in range(4):
        n, q = requeue()
        assert n == 1 and queued_ids(q) == [vid]
        aged(db, vid, OLD)

    assert db.row(vid)["status"] == "pending" and counter.data == {}


def test_requeue_stale_does_not_overwrite_row_finished_meanwhile(db, counter):
    vid = seed(db, "processing", OLD)
    counter.data[f"macalla:requeue:{vid}"] = 2
    counter.on_incr = lambda: db.sql("update videos set status='done' where id=:v", v=vid)

    n, q = requeue()

    assert n == 0 and q.jobs == []
    assert (db.row(vid)["status"], db.row(vid)["error_reason"]) == ("done", None)
