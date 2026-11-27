import os
import uuid
from pathlib import Path

# app/config.py builds Settings() at import and api_key is required.
os.environ.setdefault("API_KEY", "test")

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.hookimpl(tryfirst=True)  # before `-m` deselects by mark
def pytest_collection_modifyitems(items):
    """The folder decides the marks: integration/ and e2e/ need Docker, e2e/ is also slow."""
    for item in items:
        folder = item.path.relative_to(ROOT / "tests").parts[0]
        if folder in ("integration", "e2e"):
            item.add_marker(pytest.mark.docker)
        if folder == "e2e":
            item.add_marker(pytest.mark.slow)
    items.sort(key=lambda i: i.get_closest_marker("slow") is not None)  # e2e last: it stops the stack, Postgres included


@pytest.fixture(scope="session")
def compose():
    return yaml.safe_load(read("docker-compose.yml"))


@pytest.fixture(scope="session")
def override():
    return yaml.safe_load(read("docker-compose.override.yml"))


# --- step 1.3 API fixtures (lazy imports: static tests must not need Postgres/httpx) ---


def _patch_settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "api_key", "test-key")
    monkeypatch.setattr(settings, "allowed_user_ids", [111, 222, 333, 444, 555])
    monkeypatch.setattr(settings, "api_rate_limit", 10)
    monkeypatch.setattr(settings, "auth_fail_limit", 1000)  # many tests send wrong keys; the throttle has its own tests with the real value


def _app_and_deps():
    from app.api import deps
    from app.api.main import app

    return app, deps


@pytest.fixture
def api_nodb(monkeypatch):
    """ASGI app with fake redis/queue/resolver and a session that must never be used."""
    from api_support import Api

    _patch_settings(monkeypatch)
    app, deps = _app_and_deps()
    yield Api(app, deps)
    app.dependency_overrides.clear()


@pytest.fixture(scope="session")
def api_dburl():
    """Throwaway database migrated to head (never the dev one)."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from app.config import settings

    def fast(u):
        return u.update_query_dict({"connect_timeout": "2"})

    base = make_url(settings.db_url).set(drivername="postgresql+psycopg")
    admin = create_engine(fast(base.set(database="postgres")), isolation_level="AUTOCOMMIT")
    name = f"macalla_apitest_{uuid.uuid4().hex[:8]}"
    try:
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as e:
        pytest.skip(f"Postgres not reachable: {type(e).__name__}")
    url = base.set(database=name)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", fast(url).render_as_string(hide_password=False).replace("%", "%%"))
    command.upgrade(cfg, "head")
    yield url
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def api(api_dburl, monkeypatch):
    """ASGI app wired to the throwaway database; tables are truncated before and after each test."""
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from api_support import Api

    _patch_settings(monkeypatch)
    app, deps = _app_and_deps()
    sync = create_engine(api_dburl.update_query_dict({"connect_timeout": "2"}))
    aeng = create_async_engine(api_dburl.set(drivername="postgresql+asyncpg"), poolclass=NullPool)  # NullPool: each request runs in its own event loop
    a = Api(app, deps, engine=aeng, sync_engine=sync)
    a.reset()
    yield a
    a.reset()
    app.dependency_overrides.clear()
    sync.dispose()
