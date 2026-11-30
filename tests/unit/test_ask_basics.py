"""Asking the archive: settings, the shared length limit, the questions model, the second queue, the compose service
and the bot's API calls."""

import importlib
import json
import pkgutil
import re

import pytest
from aiohttp import web
from conftest import read
from sqlalchemy import ARRAY, DateTime, Integer

from unit.test_bot_api_client import _error_of
from unit.test_bot_api_client import _run as call_client

COLUMNS = {
    "id", "user_id", "question", "status", "error_reason", "found", "answer", "video_ids", "used", "total",
    "input_tokens", "output_tokens", "created_at",
}
FAST = "fast-worker"
QUEUE = "macalla-fast"


@pytest.mark.parametrize(
    "name,value",
    [("ask_queue_name", QUEUE), ("ask_daily_limit", 50), ("ask_rate_limit", 5), ("ask_max_input_chars", 200000),
     ("ask_queue_ttl", 60), ("ask_llm_timeout", 50), ("bot_ask_wait", 120), ("bot_ask_timeout", 300)],
)
def test_settings_ask_default_has_the_agreed_value(name, value):
    from app.config import Settings

    assert Settings.model_fields[name].default == value


def test_settings_video_queue_keeps_its_own_name():
    from app.config import Settings

    assert Settings.model_fields["queue_name"].default == "macalla-tasks"


def test_shared_ask_max_is_1000():
    import app.shared

    modules = [importlib.import_module(f"app.shared.{m.name}") for m in pkgutil.iter_modules(app.shared.__path__)]
    found = {m.ASK_MAX for m in modules if hasattr(m, "ASK_MAX")}

    assert found == {1000}


def questions_table():
    from app.db.models import Base

    return Base.metadata.tables["questions"]


def test_questions_model_has_the_planned_columns():
    assert set(questions_table().c.keys()) == COLUMNS


def test_questions_model_belongs_to_a_user_and_goes_with_it():
    (fk,) = questions_table().foreign_keys

    assert (fk.parent.name, fk.column.table.name, fk.ondelete) == ("user_id", "users", "CASCADE")


def test_questions_model_is_indexed_by_user_and_creation_time():
    indexed = [[c.name for c in i.columns] for i in questions_table().indexes]

    assert ["user_id", "created_at"] in indexed


def test_questions_model_keeps_video_ids_as_an_integer_array_and_time_with_zone():
    c = questions_table().c

    assert isinstance(c.video_ids.type, ARRAY) and isinstance(c.video_ids.type.item_type, Integer)
    assert isinstance(c.created_at.type, DateTime) and c.created_at.type.timezone


def test_ask_queue_dependency_uses_the_fast_queue():
    from app.api import deps

    assert deps.get_ask_queue().name == QUEUE


def service(compose, name=FAST) -> dict:
    return compose["services"][name]


def fast_command(compose) -> str:
    """Return what the fast worker runs, with its own environment put into the command."""
    own = service(compose)
    command = own.get("command")
    if command is None:
        command = json.loads(read("Dockerfile.worker").strip().splitlines()[-1].removeprefix("CMD "))
    text = " ".join(command) if isinstance(command, list) else command
    for key, value in own.get("environment", {}).items():
        text = re.sub(rf"\$\$?(\{{{key}\}}|{key}\b)", lambda _, v=str(value): v, text)
    return text


def test_compose_has_the_five_old_services_and_the_fast_worker(compose):
    assert sorted(compose["services"]) == sorted(["postgres", "redis", "api", "worker", "bot", FAST])


def test_compose_fast_worker_uses_the_worker_image(compose):
    fast, worker = service(compose), service(compose, "worker")

    same_build = fast.get("build", {}).get("dockerfile") == worker["build"]["dockerfile"]
    same_image = "image" in worker and fast.get("image") == worker["image"]
    assert same_build or same_image


def test_compose_fast_worker_listens_only_on_the_fast_queue(compose):
    command = fast_command(compose)

    assert "rq worker" in command and QUEUE in command and "macalla-tasks" not in command


def test_compose_fast_worker_never_requeues_videos_into_the_fast_queue(compose):
    env = service(compose)["environment"]

    # The requeue module sends stale videos to QUEUE_NAME.
    assert "app.worker.requeue" not in fast_command(compose) or env.get("QUEUE_NAME", "macalla-tasks") != QUEUE


def test_compose_fast_worker_gets_the_model_key_the_sync_database_and_redis(compose):
    env = service(compose)["environment"]

    assert "${ANTHROPIC_API_KEY" in env["ANTHROPIC_API_KEY"]
    assert env["DB_URL"].startswith("postgresql+psycopg://") and "@postgres:5432/" in env["DB_URL"]
    assert "${DB_PASSWORD}" in env["DB_URL"] and env["REDIS_URL"].startswith("redis://redis:6379/")


@pytest.mark.parametrize("secret", ["API_KEY", "TELEGRAM_BOT_TOKEN"])
def test_compose_fast_worker_gets_no_foreign_secret(compose, secret):
    assert secret not in service(compose)["environment"]


def test_compose_fast_worker_publishes_nothing_and_restarts_with_rotated_logs(compose):
    fast = service(compose)

    assert "ports" not in fast and "env_file" not in fast
    assert fast["restart"] == "unless-stopped" and fast["logging"]["options"]["max-size"]


@pytest.mark.parametrize("store", ["postgres", "redis"])
def test_compose_fast_worker_waits_for_healthy_data_stores(compose, store):
    assert service(compose)["depends_on"][store]["condition"] == "service_healthy"


def test_compose_fast_worker_env_alone_builds_settings(compose, monkeypatch):
    from app.config import Settings

    for key in ("API_KEY", "ALLOWED_USER_IDS", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    for key, value in service(compose)["environment"].items():
        monkeypatch.setenv(key, re.sub(r"\$\{[^}]*\}", "x", str(value)))

    assert Settings(_env_file=None).api_key == ""


def test_api_client_ask_posts_the_question_and_returns_its_id():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, body=await request.json(),
                    tg=request.headers.get("X-Telegram-Id"))
        return web.json_response({"id": 31}, status=202)

    result = call_client(handler, lambda c: c.ask(777, "что приготовить?"))

    assert result == {"id": 31}
    assert seen == {"method": "POST", "path": "/api/ask", "body": {"question": "что приготовить?"}, "tg": "777"}


def test_api_client_get_question_reads_the_question_of_the_user():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, tg=request.headers.get("X-Telegram-Id"))
        return web.json_response({"id": 31, "status": "pending"})

    result = call_client(handler, lambda c: c.get_question(777, 31))

    assert result == {"id": 31, "status": "pending"}
    assert seen == {"method": "GET", "path": "/api/questions/31", "tg": "777"}


def test_api_client_ask_over_the_daily_limit_keeps_the_code_and_retry_after():
    async def handler(request):
        return web.json_response({"detail": {"code": "daily_limit"}}, status=429, headers={"Retry-After": "12000"})

    error = _error_of(handler, lambda c: c.ask(777, "вопрос"))

    assert (error.status, error.code, error.retry_after) == (429, "daily_limit", 12000)
