"""The log records of one video job: stages, outcome and failure location, never the link or exception text."""

import logging
import re

import pytest
from unit.test_logging import SECRET

from integration.test_worker_stage_events import run_job
from integration.test_worker_tasks import process, result

WHERE = r"(app/)?\S+\.py:\d+ in \S+"
SEC = r"\d+\.\d s"


def records(caplog, vid):
    return [(r.levelno, r.getMessage()) for r in caplog.records
            if r.name == "app.worker.tasks" and f"video {vid}" in r.getMessage()]


def assert_records(caplog, vid, *expected):
    found = records(caplog, vid)
    assert len(found) == len(expected), found
    for (level, message), (want_level, pattern) in zip(found, expected):
        assert level == want_level and re.fullmatch(pattern, message), found
    assert SECRET not in caplog.text


def test_process_video_logs_start_each_stage_and_outcome(db, monkeypatch, caplog):
    from app.worker import tasks

    caplog.set_level(logging.INFO)
    vid = db.video()

    def run(url, existing_tags, on_stage, **kw):
        on_stage("downloading")
        on_stage("transcribing")
        return result()

    monkeypatch.setattr(tasks, "run", run)
    tasks.process_video(vid)

    info = logging.INFO
    assert_records(caplog, vid, (info, f"video {vid}: started"), (info, f"video {vid}: downloading took {SEC}"),
                   (info, f"video {vid}: transcribing took {SEC}"), (info, f"video {vid}: done in {SEC}"))


@pytest.mark.parametrize("error,level,name,code", [
    ("pipeline", logging.WARNING, "too_long", "too_long"),
    ("other", logging.ERROR, "RuntimeError", "internal_error"),
])
def test_process_video_logs_failure_location_without_texts(db, monkeypatch, caplog, error, level, name, code):
    from app.worker.pipeline import PipelineError

    caplog.set_level(logging.DEBUG)
    vid = db.video()

    process(monkeypatch, vid, PipelineError(code) if error == "pipeline" else RuntimeError(SECRET))

    assert_records(caplog, vid, (logging.INFO, f"video {vid}: started"), (level, f"video {vid} failed: {name} at {WHERE}"),
                   (logging.INFO, f"video {vid}: error {code} in {SEC}"))


def test_process_video_logs_the_failure_and_the_stage_before_a_retry(db, monkeypatch, caplog):
    from app.worker import tasks
    from app.worker.pipeline import PipelineError

    caplog.set_level(logging.DEBUG)
    vid = db.video()

    def run(url, existing_tags, on_stage, **kw):
        on_stage("downloading")
        raise PipelineError("download_failed")

    monkeypatch.setattr(tasks, "run", run)
    with pytest.raises(PipelineError):
        run_job(monkeypatch, vid, retries_left=2)

    assert_records(caplog, vid, (logging.INFO, f"video {vid}: started"),
                   (logging.WARNING, f"video {vid} failed: download_failed at {WHERE}"),
                   (logging.INFO, f"video {vid}: downloading took {SEC}"))


def test_process_video_logs_a_failed_final_save(db, monkeypatch, caplog):
    from app.worker import tasks

    caplog.set_level(logging.DEBUG)
    vid = db.video()

    def broken(*args):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(tasks, "attach_ai_tags", broken)
    process(monkeypatch, vid, result())

    assert_records(caplog, vid, (logging.INFO, f"video {vid}: started"),
                   (logging.ERROR, f"final save of video {vid} failed: RuntimeError at {WHERE}"),
                   (logging.INFO, f"video {vid}: error internal_error in {SEC}"))
