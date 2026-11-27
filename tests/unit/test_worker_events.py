"""Step 1.4-C: publish_event and stale_after, no DB and no docker."""
import pytest

from redis_support import FakeStreamRedis

KEYS = {"schema_version", "event", "video_id", "user_id", "telegram_id", "status", "error_reason"}


def publish(r, **kw):
    from app.worker.infra import publish_event

    args = dict(video_id=5, user_id=7, telegram_id=111, status="done", error_reason=None)
    args.update(kw)
    publish_event(r, **args)


# ---------------------------------------------------------------- C1


def test_publish_event_calls_xadd_with_stream_and_maxlen_from_settings():
    from app.config import settings

    r = FakeStreamRedis()

    publish(r)

    assert len(r.xadds) == 1
    name, _, kw = r.xadds[0]
    assert name == settings.events_stream
    assert kw == {"maxlen": settings.events_maxlen, "approximate": True}


def test_publish_event_fields_have_exactly_the_contract_keys():
    r = FakeStreamRedis()

    publish(r)

    assert set(r.xadds[0][1]) == KEYS


def test_publish_event_all_values_are_str():
    r = FakeStreamRedis()

    publish(r, error_reason="x")

    assert all(type(v) is str for v in r.xadds[0][1].values())


def test_publish_event_sets_version_and_event_name():
    r = FakeStreamRedis()

    publish(r)

    f = r.xadds[0][1]
    assert (f["schema_version"], f["event"]) == ("1", "video_finished")


def test_publish_event_stringifies_ids_and_status():
    r = FakeStreamRedis()

    publish(r, video_id=5, user_id=7, telegram_id=111, status="error", error_reason="download_failed")

    f = r.xadds[0][1]
    assert (f["video_id"], f["user_id"], f["telegram_id"]) == ("5", "7", "111")
    assert (f["status"], f["error_reason"]) == ("error", "download_failed")


def test_publish_event_none_error_reason_becomes_empty_string():
    r = FakeStreamRedis()

    publish(r, error_reason=None)

    assert r.xadds[0][1]["error_reason"] == ""


def test_publish_event_done_with_no_speech_keeps_reason():
    r = FakeStreamRedis()

    publish(r, status="done", error_reason="no_speech")

    f = r.xadds[0][1]
    assert (f["status"], f["error_reason"]) == ("done", "no_speech")


def test_event_version_constant_is_one():
    from app.worker.infra import EVENT_VERSION

    assert EVENT_VERSION == "1"


# ---------------------------------------------------------------- C2


def test_publish_event_has_no_url_transcript_or_summary_fields():
    r = FakeStreamRedis()

    publish(r)

    f = r.xadds[0][1]
    assert not {"url", "transcript", "summary", "ai_summary", "title", "path"} & set(f)
    joined = " ".join(f.values())
    assert "tiktok" not in joined and "http" not in joined


# ---------------------------------------------------------------- C5


def test_stale_after_is_job_timeout_plus_longest_retry_interval(monkeypatch):
    from app.config import settings
    from app.worker.requeue import stale_after

    monkeypatch.setattr(settings, "job_timeout", 100)
    monkeypatch.setattr(settings, "job_retry_intervals", [10, 50])

    assert stale_after() == 750


def test_stale_after_picks_max_not_last_interval(monkeypatch):
    from app.config import settings
    from app.worker.requeue import stale_after

    monkeypatch.setattr(settings, "job_timeout", 100)
    monkeypatch.setattr(settings, "job_retry_intervals", [50, 10])

    assert stale_after() == 750


def test_stale_after_defaults_match_settings():
    from app.config import settings
    from app.worker.requeue import stale_after

    assert stale_after() == settings.job_timeout + max(settings.job_retry_intervals) + 600
