"""The worker task hands the stored source to the pipeline."""

import pytest


@pytest.mark.parametrize("source,url", [
    ("instagram", "https://www.instagram.com/reel/DAbc_12-xY9/"),
    ("tiktok", "https://www.tiktok.com/@u/video/7300000000000000001"),
])
def test_process_video_passes_the_stored_source_to_run(db, monkeypatch, source, url):
    from app.worker import tasks
    from app.worker.pipeline import PipelineError

    seen = []

    def fake_run(run_url, existing_tags, **kw):
        seen.append((run_url, kw.get("source")))
        raise PipelineError("photo_unsupported")

    monkeypatch.setattr(tasks, "run", fake_run)
    vid = db.video(url=url, source=source)

    tasks.process_video(vid)

    assert seen == [(url, source)]
    assert (db.row(vid)["status"], db.row(vid)["error_reason"]) == ("error", "photo_unsupported")
