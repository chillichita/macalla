"""The common log format, the crash location without exception text, the service wiring and the voice job records."""

import json
import logging
import os
import re
import subprocess
import sys
import traceback

import pytest
from conftest import ROOT, read
from voice_support import unit_app

APP_SERVICES = ["api", "worker", "fast-worker", "bot"]
NOISY = ["httpx", "httpx2", "httpcore", "httpcore2", "anthropic"]
SECRET = "секрет https://www.tiktok.com/@u/video/7300000000000000001"
LINE = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ INFO app\.worker\.tasks: сообщение"


def setup_on_clean_root(monkeypatch, level="INFO", after=lambda: None, times=1):
    """Run setup_logging as in a fresh process, call after() and put the global logging state back."""
    from app.config import settings
    from app.shared.logs import setup_logging

    monkeypatch.setattr(settings, "log_level", level)
    loggers = [logging.getLogger(n) for n in ("", "uvicorn", *NOISY)]
    saved = [(lg, lg.level, lg.handlers[:], lg.propagate) for lg in loggers]
    try:
        # Patched inside the test body, because pytest adds its own root handler after the fixtures ran.
        with monkeypatch.context() as m:
            m.setattr(logging.root, "handlers", [])
            for _ in range(times):
                setup_logging()
            return after()
    finally:
        for lg, lvl, handlers, propagate in saved:
            lg.setLevel(lvl)
            lg.handlers[:] = handlers
            lg.propagate = propagate


def test_settings_log_level_default_is_info():
    from app.config import Settings

    assert Settings.model_fields["log_level"].default == "INFO"


def test_settings_log_level_is_read_from_the_environment(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("LOG_LEVEL", "debug")

    assert Settings(_env_file=None).log_level.upper() == "DEBUG"


def test_setup_logging_writes_the_common_line_to_stdout(monkeypatch, capsys):
    setup_on_clean_root(monkeypatch, after=lambda: logging.getLogger("app.worker.tasks").info("сообщение"))

    out, err = capsys.readouterr()
    assert re.fullmatch(LINE, out.strip()), out
    assert err == ""


def test_setup_logging_writes_time_in_utc(monkeypatch):
    def format_epoch():
        record = logging.LogRecord("app.x", logging.INFO, __file__, 1, "m", None, None)
        record.created = 0
        return logging.root.handlers[0].format(record)

    assert setup_on_clean_root(monkeypatch, after=format_epoch) == "1970-01-01T00:00:00Z INFO app.x: m"


@pytest.mark.parametrize("value", ["debug", "WARNING", "Error"])
def test_setup_logging_takes_the_level_from_the_setting_in_any_case(monkeypatch, value):
    level = setup_on_clean_root(monkeypatch, level=value, after=lambda: logging.root.level)

    assert level == getattr(logging, value.upper())


@pytest.mark.parametrize("value", ["DEBUG", "INFO"])
def test_setup_logging_keeps_http_libraries_at_warning(monkeypatch, value):
    levels = setup_on_clean_root(monkeypatch, level=value, after=lambda: [logging.getLogger(n).level for n in NOISY])

    assert levels == [logging.WARNING] * len(NOISY)


def test_setup_logging_called_twice_keeps_one_handler(monkeypatch):
    count = setup_on_clean_root(monkeypatch, times=2, after=lambda: len(logging.root.handlers))

    assert count == 1


def test_setup_logging_moves_uvicorn_lines_to_the_root_handler(monkeypatch):
    uvicorn = logging.getLogger("uvicorn")
    monkeypatch.setattr(uvicorn, "handlers", [logging.NullHandler()])
    monkeypatch.setattr(uvicorn, "propagate", False)

    state = setup_on_clean_root(monkeypatch, after=lambda: (list(uvicorn.handlers), uvicorn.propagate))

    assert state == ([], True)


@pytest.mark.parametrize("module", ["app.worker", "app.api.main"])
def test_import_of_the_service_module_sets_up_logging(module):
    code = f"import logging, {module}; logging.getLogger('app.worker.tasks').info('сообщение')"
    env = os.environ | {"LOG_LEVEL": "INFO", "PYTHONIOENCODING": "utf-8"}

    run = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=60
    )

    assert run.returncode == 0, run.stderr
    assert re.search(LINE, run.stdout), run.stdout + run.stderr


@pytest.mark.parametrize("path", ["app/bot/main.py", "app/worker/requeue.py"])
def test_entry_point_has_no_basic_config_of_its_own(path):
    assert "basicConfig" not in read(path)


def test_bot_entry_point_sets_up_logging():
    assert "setup_logging()" in read("app/bot/main.py")


def test_log_level_hides_lines_of_a_library_that_sets_its_own_level(monkeypatch, capsys):
    library = logging.getLogger("rq.worker")
    monkeypatch.setattr(library, "level", logging.INFO)

    setup_on_clean_root(monkeypatch, level="WARNING", after=lambda: library.info("Job OK"))

    assert capsys.readouterr().out == ""


def test_unknown_log_level_falls_back_to_info_with_a_warning(monkeypatch, capsys):
    level = setup_on_clean_root(monkeypatch, level="verbose", after=lambda: logging.root.level)

    assert level == logging.INFO
    assert "WARNING app.shared.logs: unknown LOG_LEVEL" in capsys.readouterr().out


def fail_with_secrets():
    try:
        raise KeyError(SECRET)
    except KeyError:
        raise RuntimeError(f"{SECRET}\nDETAIL: {SECRET}\n[SQL: {SECRET}]")


@pytest.mark.parametrize("style", ["exc_info", "in_the_message"])
def test_traceback_in_a_line_has_frames_and_types_but_no_exception_text(monkeypatch, capsys, style):
    def log_failure():
        try:
            fail_with_secrets()
        except RuntimeError:
            if style == "exc_info":
                logging.getLogger("uvicorn.error").exception("request failed")
            else:
                # RQ formats the traceback itself and passes it as a message argument.
                logging.getLogger("rq.worker").error("request failed\n%s", traceback.format_exc())

    setup_on_clean_root(monkeypatch, after=log_failure)

    out = capsys.readouterr().out
    assert "request failed" in out and "in fail_with_secrets" in out
    assert re.search(r"^KeyError$", out, re.M) and re.search(r"^RuntimeError$", out, re.M), out
    assert "секрет" not in out and "tiktok" not in out, out


def function_in(path, module, source, name):
    """Compile a function that reports the given file and module in its traceback frame."""
    namespace = {"__name__": module}
    exec(compile(source, str(path), "exec"), namespace)
    return namespace[name]


def app_function(filename="pipeline", name="_ytdlp"):
    source = f"def {name}(call):\n    call()\n"
    return function_in(ROOT / "app" / "worker" / f"{filename}.py", f"app.worker.{filename}", source, name)


@pytest.fixture
def outside(tmp_path):
    source = f"def boom():\n    detail = {SECRET!r}\n    raise RuntimeError(detail)\n"
    return function_in(tmp_path / "vendor" / "thing.py", "thing", source, "boom")


def where_of(function, *args) -> str:
    from app.shared.logs import where

    try:
        function(*args)
    except RuntimeError as e:
        return where(e)
    raise AssertionError("the function did not raise")


def test_where_names_the_app_frame_rather_than_the_deeper_library_frame(outside):
    assert where_of(app_function(), outside) == "app/worker/pipeline.py:2 in _ytdlp"


def test_where_takes_the_deepest_of_the_app_frames(outside):
    inner = app_function()

    result = where_of(app_function("tasks", "process_video"), lambda: inner(outside))

    assert result == "app/worker/pipeline.py:2 in _ytdlp"


def test_where_without_an_app_frame_gives_the_bare_file_name_of_the_deepest_frame(outside):
    assert where_of(outside) == "thing.py:3 in boom"


def test_where_without_a_traceback_is_unknown():
    from app.shared.logs import where

    assert where(RuntimeError(SECRET)) == "unknown"


@pytest.mark.parametrize("name", APP_SERVICES)
def test_compose_app_service_gets_log_level(compose, name):
    assert compose["services"][name]["environment"]["LOG_LEVEL"] == "${LOG_LEVEL:-INFO}"


def test_worker_image_command_loads_app_worker_before_rq_logging():
    command = json.loads(read("Dockerfile.worker").strip().splitlines()[-1].removeprefix("CMD "))

    assert re.search(r"rq worker [^;&]*-c app\.worker\b", " ".join(command))


def test_compose_fast_worker_command_loads_app_worker_before_rq_logging(compose):
    command = " ".join(compose["services"]["fast-worker"]["command"])

    assert re.search(r"rq worker [^;&]*-c app\.worker\b", command)


@pytest.fixture
def voice(api_nodb, monkeypatch, tmp_path):
    return unit_app(api_nodb, monkeypatch, tmp_path)


def test_recognize_failure_logs_one_warning_with_the_location_and_no_exception_text(voice, caplog):
    caplog.set_level(logging.DEBUG)
    voice.accept()
    voice.speech.error = RuntimeError(SECRET)

    voice.recognize_failing()

    (record,) = [r for r in caplog.records if r.getMessage().startswith("voice not recognized:")]
    assert (record.name, record.levelno) == ("app.worker.voice", logging.WARNING)
    assert re.fullmatch(r"voice not recognized: \w+ .*at app/\S+\.py:\d+ in \S+", record.getMessage())
    assert SECRET not in caplog.text
