"""Step 1.4-B without DB/docker: enqueue policy, transcribe timeout, PipelineError.transient, pacing, video lock, run(pace=)."""
import math
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from redis.lock import Lock

from redis_support import FakeLockRedis
from unit.test_worker_pipeline import URL, env  # noqa: F401  (env fixture is reused for run(pace=))

PACE_KEY = "macalla:pace"


@pytest.fixture
def rd(monkeypatch):
    # Lock caches its Lua scripts on the class at first use; keep the fake's scripts out of other tests.
    for attr in ("lua_release", "lua_extend", "lua_reacquire"):
        monkeypatch.setattr(Lock, attr, None)
    return FakeLockRedis()


# ---------------------------------------------------------------- B1


def test_job_constant_is_process_video_dotted_path():
    from app.shared.jobs import JOB

    assert JOB == "app.worker.tasks.process_video"


def test_enqueue_video_passes_timeout_and_retry_policy():
    from rq import Retry

    from api_support import FakeQueue
    from app.shared.jobs import JOB, enqueue_video

    q = FakeQueue()

    enqueue_video(q, 42)

    ((func, args, kw),) = q.jobs
    assert func == JOB and args == (42,)
    from app.config import settings

    assert kw["job_timeout"] == settings.job_timeout
    assert isinstance(kw["retry"], Retry)
    assert kw["retry"].max == 3 and kw["retry"].intervals == [30, 120, 480]


# ---------------------------------------------------------------- B3


def _fake_whisper(monkeypatch, model_cls):
    fw = types.ModuleType("faster_whisper")
    fw.WhisperModel = model_cls
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    from app.worker import pipeline as p

    if hasattr(p, "WhisperModel"):
        monkeypatch.setattr(p, "WhisperModel", model_cls)
    return p


def test_transcribe_hanging_whisper_raises_transcribe_failed_after_timeout(monkeypatch):
    release = threading.Event()

    class Hang:
        def __init__(self, *a, **kw):
            pass

        def transcribe(self, *a, **kw):
            release.wait(30)  # released in finally so the daemon thread does not outlive the test
            return iter([]), SimpleNamespace(language="ru")

    p = _fake_whisper(monkeypatch, Hang)
    monkeypatch.setattr(p.settings, "transcribe_timeout", 0.3)
    t0 = time.monotonic()
    try:
        with pytest.raises(p.PipelineError) as ei:
            p.transcribe(Path("audio.wav"))
        elapsed = time.monotonic() - t0
    finally:
        release.set()

    assert ei.value.code == "transcribe_timeout" and not ei.value.transient
    assert 0.2 <= elapsed < 5


def test_transcribe_timeout_grows_with_duration(monkeypatch):
    class Slow:
        def __init__(self, *a, **kw):
            pass

        def transcribe(self, *a, **kw):
            time.sleep(0.5)
            return iter([SimpleNamespace(text="Привет, это тестовая речь", no_speech_prob=0.0)]), SimpleNamespace(language="ru")

    p = _fake_whisper(monkeypatch, Slow)
    monkeypatch.setattr(p.settings, "transcribe_timeout", 0.1)

    with pytest.raises(p.PipelineError):
        p.transcribe(Path("audio.wav"))
    text, _ = p.transcribe(Path("audio.wav"), duration=2)  # limit = max(0.1, 4)

    assert text


def test_transcribe_fast_whisper_returns_text_and_language(monkeypatch):
    class Fast:
        def __init__(self, *a, **kw):
            pass

        def transcribe(self, *a, **kw):
            seg = SimpleNamespace(text="Привет, это тестовая речь", no_speech_prob=0.0)
            return iter([seg]), SimpleNamespace(language="ru")

    p = _fake_whisper(monkeypatch, Fast)

    text, lang = p.transcribe(Path("audio.wav"))

    assert "Привет, это тестовая речь" in text and lang == "ru"


# ---------------------------------------------------------------- B4


@pytest.mark.parametrize("code", ["download_failed", "transcribe_failed", "llm_error"])
def test_pipeline_error_transient_for_temporary_codes(code):
    from app.worker.pipeline import PipelineError

    assert PipelineError(code).transient is True


@pytest.mark.parametrize("code", ["too_long", "too_large", "audio_failed", "internal_error"])
def test_pipeline_error_not_transient_for_permanent_codes(code):
    from app.worker.pipeline import PipelineError

    assert PipelineError(code).transient is False


# ---------------------------------------------------------------- B5


def test_pace_download_free_key_does_not_sleep_and_sets_key_with_ceil_ttl(rd):
    from app.config import settings
    from app.worker.infra import pace_download

    sleeps, bounds = [], []

    def uniform(a, b):
        bounds.append((a, b))
        return 4.2

    pace_download(rd, sleep=sleeps.append, uniform=uniform)

    assert sleeps == []
    assert bounds == [(settings.download_delay_min, settings.download_delay_max)]
    ((name, ex, _px, nx),) = rd.set_calls
    assert name == PACE_KEY and nx is True and ex == math.ceil(4.2)


def test_pace_download_default_pause_ttl_is_between_3_and_10(rd):
    from app.worker.infra import pace_download

    pace_download(rd, sleep=lambda s: None)

    assert 3 <= rd.set_calls[0][1] <= 10


def test_pace_download_busy_key_sleeps_in_steps_until_released(rd):
    from app.worker.infra import pace_download

    rd.data[PACE_KEY] = b"1"
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) == 3:
            rd.expire(PACE_KEY)

    pace_download(rd, sleep=sleep, uniform=lambda a, b: 3)

    assert len(sleeps) == 3 and all(0 < s <= 1 for s in sleeps)
    assert PACE_KEY in rd.data  # taken by this call after the wait


def test_pace_download_busy_key_gives_up_after_delay_max_plus_5(rd, monkeypatch):
    from app.config import settings
    from app.worker.infra import pace_download

    rd.data[PACE_KEY] = b"1"
    clock, sleeps = [1000.0], []

    def sleep(s):
        sleeps.append(s)
        clock[0] += s
        assert len(sleeps) < 500, "pace_download never gives up"

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "time", lambda: clock[0])

    pace_download(rd, sleep=sleep, uniform=lambda a, b: 3)

    limit = settings.download_delay_max + 5
    assert limit - 1 <= sum(sleeps) <= limit + 1


def test_pace_download_two_calls_sharing_redis_do_not_start_together(rd):
    from app.worker.infra import pace_download

    first, second = [], []

    pace_download(rd, sleep=first.append, uniform=lambda a, b: 3)
    pace_download(rd, sleep=lambda s: (second.append(s), rd.expire(PACE_KEY)), uniform=lambda a, b: 3)

    assert first == []
    assert len(second) >= 1


# ---------------------------------------------------------------- B6


def test_video_lock_name_contains_user_id_and_url_hash(rd):
    from app.worker.infra import video_lock

    assert video_lock(rd, 7, "abc123").name == "macalla:lock:7:abc123"


def test_video_lock_has_short_ttl_and_is_non_blocking(rd):
    from app.worker.infra import video_lock

    lock = video_lock(rd, 7, "abc123")

    assert lock.timeout == 60  # a killed process frees the video within a minute
    assert lock.blocking is False


def test_video_lock_can_be_renewed_from_another_thread(rd):
    from app.worker.infra import video_lock

    lock = video_lock(rd, 7, "h")
    lock.acquire()
    got = []

    t = threading.Thread(target=lambda: got.append(lock.reacquire()))
    t.start()
    t.join(5)

    assert got == [True]


def test_video_lock_second_acquire_of_same_key_fails(rd):
    from app.worker.infra import video_lock

    assert video_lock(rd, 7, "h").acquire() is True
    assert video_lock(rd, 7, "h").acquire() is False


def test_video_lock_other_user_same_hash_is_independent(rd):
    from app.worker.infra import video_lock

    assert video_lock(rd, 7, "h").acquire() is True
    assert video_lock(rd, 8, "h").acquire() is True


def test_video_lock_release_frees_the_key(rd):
    from app.worker.infra import video_lock

    lock = video_lock(rd, 7, "h")
    lock.acquire()
    lock.release()

    assert video_lock(rd, 7, "h").acquire() is True


# ---------------------------------------------------------------- B7


def test_run_calls_pace_before_fetch_info(env):  # noqa: F811
    seen = []

    env.run(pace=lambda: seen.append(len(env.calls)))

    assert seen == [0]
    assert len(env.calls) == 3


def test_run_pace_is_called_once_per_run(env):  # noqa: F811
    seen = []

    env.run(pace=lambda: seen.append(1))

    assert seen == [1]


def test_run_without_pace_works_as_before(env):  # noqa: F811
    assert env.run().transcript == "Привет, это тестовая речь"


def test_run_pace_error_propagates_before_any_subprocess(env):  # noqa: F811
    def boom():
        raise RuntimeError("redis down")

    with pytest.raises(RuntimeError):
        env.run(pace=boom)

    assert env.calls == []


# ---------------------------------------------------------------- B9


def test_worker_cmd_runs_rq_worker_with_scheduler():
    from conftest import read

    cmd = [ln for ln in read("Dockerfile.worker").splitlines() if ln.strip()][-1]

    assert "exec rq worker" in cmd and "--with-scheduler" in cmd
