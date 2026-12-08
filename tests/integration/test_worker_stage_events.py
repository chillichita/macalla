"""process_video announces each stage in the event stream, and a lost announcement changes nothing."""

from types import SimpleNamespace

import pytest
import redis.exceptions
from unit import test_worker_pipeline as wp

from app.config import settings
from integration import test_worker_tasks_c as tasks_c
from integration.conftest import TG_A, TG_B

env = wp.env
rd = tasks_c.rd

# The real pipeline runs here, so only yt-dlp, ffmpeg, Whisper and Anthropic are faked.
FULL = ["downloading", "transcribing", "summarizing", "video_finished"]


def run_job(monkeypatch, vid, retries_left=2):
    """Run the job as RQ would; retries_left=None means there is no RQ context."""
    from app.worker import tasks

    job = None if retries_left is None else SimpleNamespace(retries_left=retries_left)
    monkeypatch.setattr(tasks, "get_current_job", lambda *a, **k: job)
    return tasks.process_video(vid)


def published(rd) -> list[dict]:
    return [f for _, f, _ in rd.xadds]


def names(rd) -> list[str]:
    """Return the stage of each stage event and the event name of any other, in stream order."""
    return [f["stage"] if f["event"] == "video_stage" else f["event"] for f in published(rd)]


def stage_event(db, vid, stage, tg=TG_A, number=None) -> dict:
    return {
        "schema_version": "1", "event": "video_stage", "video_id": str(number or vid), "user_id": str(db.row(vid)["user_id"]),
        "telegram_id": str(tg), "stage": stage,
    }


def break_download(env):
    env.fail["download"] = "rc"


def break_whisper(env):
    env.whisper_raises = RuntimeError("boom")


def break_llm(env):
    env.llm_raises = env.anthropic.APIError("boom")


def break_stage_publishing(monkeypatch, rd, error) -> list[str]:
    """Make xadd raise for stage events only and return the list of the stages that were tried."""
    real, tried = rd.xadd, []

    def xadd(name, fields, *a, **kw):
        if fields.get("event") == "video_stage":
            tried.append(fields["stage"])
            raise error
        return real(name, fields, *a, **kw)

    monkeypatch.setattr(rd, "xadd", xadd)
    return tried


def test_process_video_success_publishes_the_stages_in_order_then_finished(db, rd, env, monkeypatch):
    vid = db.video()

    run_job(monkeypatch, vid)

    assert names(rd) == FULL


def test_process_video_stage_events_have_exactly_the_contract_fields(db, rd, env, monkeypatch):
    vid = db.video()

    run_job(monkeypatch, vid)

    assert published(rd)[:-1] == [stage_event(db, vid, s) for s in FULL[:-1]]


def test_process_video_stage_events_leave_the_finished_event_unchanged(db, rd, env, monkeypatch):
    vid = db.video()

    run_job(monkeypatch, vid)

    assert len(published(rd)) == len(FULL)
    assert published(rd)[-1] == {
        "schema_version": "1", "event": "video_finished", "video_id": str(vid),
        "user_id": str(db.row(vid)["user_id"]), "telegram_id": str(TG_A), "status": "done", "error_reason": "",
    }


def test_process_video_stage_events_carry_the_ids_of_the_video_owner(db, rd, env, monkeypatch):
    db.video(TG_A)
    vid = db.video(TG_B)

    run_job(monkeypatch, vid)

    assert published(rd)[:-1] == [stage_event(db, vid, s, tg=TG_B, number=1) for s in FULL[:-1]]


def test_process_video_stage_events_go_to_the_events_stream_with_maxlen(db, rd, env, monkeypatch):
    vid = db.video()

    run_job(monkeypatch, vid)

    expected = (settings.events_stream, {"maxlen": settings.events_maxlen, "approximate": True})
    assert [(name, kw) for name, f, kw in rd.xadds if f["event"] == "video_stage"] == [expected] * 3


def test_process_video_events_carry_no_link_or_video_text(db, rd, env, monkeypatch):
    env.info.update(title="marker-title", uploader="marker-author", description="marker-description",
                    tags=["marker-tag"])
    env.segments = [wp.seg("marker-speech in the video")]
    env.llm_content = [wp.tool_block(summary="marker-summary", tags=["marker-llm"])]
    vid = db.video()

    run_job(monkeypatch, vid)

    assert len(published(rd)) == len(FULL)
    joined = " ".join(str(v) for f in published(rd) for v in f.values())
    assert not [word for word in ("marker", "tiktok", "http") if word in joined]


@pytest.mark.parametrize(
    "index,subprocess_calls,whisper_calls,llm_calls",
    [(0, 0, 0, 0), (1, 3, 0, 0), (2, 3, 1, 0)],
    ids=["downloading", "transcribing", "summarizing"],
)
def test_process_video_stage_is_published_before_the_work_it_names(
        db, rd, env, monkeypatch, index, subprocess_calls, whisper_calls, llm_calls):
    done = []
    rd.before_xadd = lambda: done.append((len(env.calls), len(env.whisper_calls), len(env.llm_calls)))
    vid = db.video()

    run_job(monkeypatch, vid)

    assert names(rd) == FULL
    # The three subprocess calls are the metadata request, the download and the audio extraction.
    assert done[index] == (subprocess_calls, whisper_calls, llm_calls)


def test_process_video_without_speech_with_description_announces_summarizing(db, rd, env, monkeypatch):
    env.segments = []
    vid = db.video()

    run_job(monkeypatch, vid)

    assert names(rd) == FULL


def test_process_video_with_nothing_to_summarize_still_reaches_finished(db, rd, env, monkeypatch):
    env.segments = []
    env.info.update(description="", tags=[])
    vid = db.video()

    run_job(monkeypatch, vid)

    assert env.llm_calls == []
    # The plan allows "summarizing" to be absent here.
    assert names(rd) in (FULL, ["downloading", "transcribing", "video_finished"])


@pytest.mark.parametrize(
    "breaker,stages",
    [
        (break_download, ["downloading"]),
        (break_whisper, ["downloading", "transcribing"]),
        (break_llm, ["downloading", "transcribing", "summarizing"]),
    ],
    ids=["download", "transcribe", "llm"],
)
def test_process_video_transient_failure_with_retries_left_announces_retrying(
        db, rd, env, monkeypatch, breaker, stages):
    from app.worker.pipeline import PipelineError

    breaker(env)
    vid = db.video()

    with pytest.raises(PipelineError):
        run_job(monkeypatch, vid, retries_left=2)

    assert names(rd) == [*stages, "retrying"]
    assert published(rd)[-1] == stage_event(db, vid, "retrying")


@pytest.mark.parametrize("retries_left", [0, None], ids=["last_attempt", "no_rq_job"])
def test_process_video_transient_failure_without_retries_announces_no_retrying(
        db, rd, env, monkeypatch, retries_left):
    break_download(env)
    vid = db.video()

    run_job(monkeypatch, vid, retries_left=retries_left)

    assert names(rd) == ["downloading", "video_finished"]


def test_process_video_permanent_failure_with_retries_left_announces_no_retrying(db, rd, env, monkeypatch):
    env.info["duration"] = 99999
    vid = db.video()

    run_job(monkeypatch, vid, retries_left=2)

    assert names(rd) == ["downloading", "video_finished"]


def test_process_video_next_attempt_announces_the_stages_again(db, rd, env, monkeypatch):
    from app.worker.infra import PACE_KEY
    from app.worker.pipeline import PipelineError

    break_download(env)
    vid = db.video()
    with pytest.raises(PipelineError):
        run_job(monkeypatch, vid, retries_left=2)
    env.fail.clear()
    # The fake never expires keys, and a held download pause would block the second attempt.
    rd.expire(PACE_KEY)

    run_job(monkeypatch, vid, retries_left=1)

    assert names(rd) == ["downloading", "retrying", *FULL]


PUBLISH_ERRORS = [redis.exceptions.ConnectionError("events-host:6379 refused"), RuntimeError("boom")]


@pytest.mark.parametrize("error", PUBLISH_ERRORS, ids=["redis_down", "unexpected"])
def test_process_video_stage_publish_failure_does_not_affect_processing(db, rd, env, monkeypatch, error):
    tried = break_stage_publishing(monkeypatch, rd, error)
    vid = db.video()

    assert run_job(monkeypatch, vid) is None

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("done", None)
    assert row["ai_summary"].endswith(": Короткое резюме")
    assert tried == ["downloading", "transcribing", "summarizing"]
    assert names(rd) == ["video_finished"]


@pytest.mark.parametrize("error", PUBLISH_ERRORS, ids=["redis_down", "unexpected"])
def test_process_video_stage_publish_failure_keeps_the_automatic_retry(db, rd, env, monkeypatch, error):
    from app.worker.pipeline import PipelineError

    tried = break_stage_publishing(monkeypatch, rd, error)
    break_download(env)
    vid = db.video()

    # RQ retries only if the pipeline's own error comes out, not the publishing one.
    with pytest.raises(PipelineError):
        run_job(monkeypatch, vid, retries_left=2)

    assert "retrying" in tried
    assert db.row(vid)["status"] == "pending"


def test_process_video_time_limit_during_stage_publishing_still_ends_the_job(db, rd, env, monkeypatch):
    from rq.timeouts import JobTimeoutException

    break_stage_publishing(monkeypatch, rd, JobTimeoutException("limit"))
    vid = db.video()

    run_job(monkeypatch, vid)

    row = db.row(vid)
    assert (row["status"], row["error_reason"]) == ("error", "timeout")
    assert env.llm_calls == []
