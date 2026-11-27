import pytest

from app.config import Settings


def make(monkeypatch, **env):
    for k in ("API_KEY", "ALLOWED_USER_IDS", "QUEUE_NAME", "API_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # Never read the real .env.
    return Settings(_env_file=None)


def test_api_refuses_to_start_without_api_key(monkeypatch):
    import importlib

    import app.api.main as main

    monkeypatch.setattr(main.settings, "api_key", "")
    with pytest.raises(RuntimeError, match="API_KEY"):
        importlib.reload(main)
    monkeypatch.undo()
    # Reload once more to leave the module in a good state.
    importlib.reload(main)


def test_allowed_user_ids_default_denies_everyone(monkeypatch):
    assert make(monkeypatch, API_KEY="k").allowed_user_ids == []


def test_allowed_user_ids_parses_json_list(monkeypatch):
    assert make(monkeypatch, API_KEY="k", ALLOWED_USER_IDS="[1,2]").allowed_user_ids == [1, 2]


def test_queue_name_default(monkeypatch):
    s = make(monkeypatch, API_KEY="k")
    assert s.queue_name == "macalla-tasks"
    assert s.api_url == "http://localhost:8000"


def test_pipeline_limits_defaults(monkeypatch):
    s = make(monkeypatch, API_KEY="k")
    assert (s.max_duration_sec, s.max_filesize_mb, s.llm_max_input_chars, s.ffmpeg_timeout) == (1800, 500, 20000, 120)


def test_job_timeout_covers_sum_of_pipeline_stages(monkeypatch):
    s = make(monkeypatch, API_KEY="k")
    stages = 2 * s.download_timeout + s.ffmpeg_timeout + max(s.transcribe_timeout, 2 * s.max_duration_sec) + s.llm_timeout + s.download_delay_max
    assert s.job_timeout >= stages


def test_job_retry_intervals_is_non_empty_list_of_non_negative_ints(monkeypatch):
    iv = make(monkeypatch, API_KEY="k").job_retry_intervals
    assert isinstance(iv, list) and iv
    assert all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in iv)


def test_events_stream_is_non_empty_string(monkeypatch):
    s = make(monkeypatch, API_KEY="k")
    assert isinstance(s.events_stream, str) and s.events_stream


def test_events_maxlen_is_positive_int(monkeypatch):
    s = make(monkeypatch, API_KEY="k")
    assert isinstance(s.events_maxlen, int) and s.events_maxlen > 0
