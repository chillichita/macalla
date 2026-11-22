import re

import pytest

from conftest import read

SERVICES = ["postgres", "redis", "api", "worker", "bot"]
APP_SERVICES = ["api", "worker", "bot"]


def svc(compose, name):
    return compose["services"][name]


def env(compose, name):
    return svc(compose, name).get("environment", {})


def test_all_five_services_present(compose):
    assert sorted(compose["services"]) == sorted(SERVICES)


def test_postgres_image_is_pgvector(compose):
    assert svc(compose, "postgres")["image"] == "pgvector/pgvector:pg17"


@pytest.mark.parametrize("name", ["postgres", "redis"])
def test_data_stores_publish_nothing_in_base(compose, name):
    assert "ports" not in svc(compose, name)


@pytest.mark.parametrize("name", ["postgres", "redis"])
def test_override_binds_data_stores_to_loopback(override, name):
    ports = override["services"][name]["ports"]
    assert ports and all(p.startswith("127.0.0.1:") for p in ports)
    container_port = {"postgres": "5432", "redis": "6379"}[name]
    assert all(p.endswith(f":{container_port}") for p in ports)


def test_api_bound_to_loopback(compose):
    assert svc(compose, "api")["ports"] == ["127.0.0.1:8000:8000"]


@pytest.mark.parametrize("name", APP_SERVICES)
def test_container_urls_use_service_names(compose, name):
    e = env(compose, name)
    assert "localhost" not in str(e)
    if "REDIS_URL" in e:
        assert e["REDIS_URL"].startswith("redis://redis:6379/")
    if "DB_URL" in e:
        assert "@postgres:5432/" in e["DB_URL"]


def test_db_driver_per_service(compose):
    # API is async, worker is sync (plan 1.2)
    assert env(compose, "api")["DB_URL"].startswith("postgresql+asyncpg://")
    assert env(compose, "worker")["DB_URL"].startswith("postgresql+psycopg://")
    assert "psycopg" in read("requirements-worker.txt")


def test_worker_env_alone_builds_settings(compose, monkeypatch):
    # the worker does not get API_KEY; importing settings there must not crash
    from app.config import Settings

    for k in ("API_KEY", "ALLOWED_USER_IDS", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env(compose, "worker").items():
        monkeypatch.setenv(k, re.sub(r"\$\{[^}]*\}", "x", str(v)))
    assert Settings(_env_file=None).api_key == ""


def test_db_password_comes_from_env_not_literal(compose):
    assert "${DB_PASSWORD" in env(compose, "postgres")["POSTGRES_PASSWORD"]
    for name in ("api", "worker"):
        assert "${DB_PASSWORD}" in env(compose, name)["DB_URL"]
    assert ":macalla@" not in read("docker-compose.yml")
    assert re.search(r"^DB_PASSWORD=", read(".env.example"), re.M)


def test_no_env_file_anywhere(compose):
    assert all("env_file" not in s for s in compose["services"].values())


@pytest.mark.parametrize("name", SERVICES)
def test_restart_policy(compose, name):
    assert svc(compose, name)["restart"] == "unless-stopped"


def test_bot_waits_for_healthy_api(compose):
    assert svc(compose, "bot")["depends_on"]["api"]["condition"] == "service_healthy"
    assert "healthcheck" in svc(compose, "api")


def test_secret_scoping(compose):
    assert "ANTHROPIC_API_KEY" in env(compose, "worker")
    assert "ANTHROPIC_API_KEY" not in env(compose, "api") | env(compose, "bot")
    assert "TELEGRAM_BOT_TOKEN" in env(compose, "bot")
    assert "TELEGRAM_BOT_TOKEN" not in env(compose, "api") | env(compose, "worker")
    assert "API_KEY" not in env(compose, "worker")


def test_worker_queue_matches_settings_default(compose, monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("QUEUE_NAME", raising=False)
    monkeypatch.setenv("API_KEY", "k")
    assert env(compose, "worker")["QUEUE_NAME"] == Settings(_env_file=None).queue_name


def test_worker_resilience_settings(compose):
    w = svc(compose, "worker")
    assert w["shm_size"] and w["stop_grace_period"]


@pytest.mark.parametrize("name", SERVICES)
def test_log_rotation(compose, name):
    assert svc(compose, name)["logging"]["options"]["max-size"]


def test_required_vars_documented_in_env_example():
    required = set(re.findall(r"\$\{(\w+):\?", read("docker-compose.yml")))
    example = read(".env.example")
    assert required
    for var in required:
        assert re.search(rf"^{var}=", example, re.M), var
