import os
import uuid
from pathlib import Path

# app.api.main refuses to import without an API key.
os.environ.setdefault("API_KEY", "test")
# A new connection to Docker Desktop on Windows can stall until the connect timeout, 130 s by default in psycopg.
os.environ.setdefault("PGCONNECT_TIMEOUT", "2")

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


# Run before -m deselects tests by mark.
@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Mark tests by folder: integration/ and e2e/ need Docker, and e2e/ is also slow."""
    for item in items:
        folder = item.path.relative_to(ROOT / "tests").parts[0]
        if folder in ("integration", "e2e"):
            item.add_marker(pytest.mark.docker)
        if folder == "e2e":
            item.add_marker(pytest.mark.slow)
    # Run e2e last, because it stops the stack, Postgres included.
    items.sort(key=lambda i: i.get_closest_marker("slow") is not None)


class FakeQueue:
    """The API side of the deferred links, to mix into a fake client."""

    @property
    def deferred(self):
        return self.__dict__.setdefault("_deferred", {})

    async def defer_links(self, tg, urls):
        self.deferred.setdefault(tg, []).extend(urls)

    async def first_link(self, tg):
        urls = self.deferred.get(tg)
        return {"id": 1, "url": urls[0]} if urls else None

    async def drop_link(self, tg, link_id):
        self.deferred[tg].pop(0)


class FakeStore:
    def __init__(self):
        self.msgs, self.batch, self.prev, self.back = {}, set(), {}, set()

    async def set_msg(self, vid, chat, msg, back=False):
        self.msgs[chat, vid] = (chat, msg)
        self.back.discard((chat, vid))
        if back:
            self.back.add((chat, vid))

    async def get_msg(self, chat, vid):
        return self.msgs.get((chat, vid))

    async def msg_has_back(self, chat, vid):
        return (chat, vid) in self.back

    async def forget_msg(self, chat, vid):
        self.msgs.pop((chat, vid), None)
        self.back.discard((chat, vid))

    async def set_batch(self, chat, vid):
        self.batch.add((chat, vid))

    async def in_batch(self, chat, vid):
        return (chat, vid) in self.batch

    async def end_batch(self, chat, vid):
        self.batch.discard((chat, vid))

    # Deleting an entry from prev stands for the expiry of its TTL.
    async def set_prev_note(self, telegram_id, video_id, note):
        old = self.prev.get((telegram_id, video_id))
        ver = old["ver"] + 1 if old else 1
        self.prev[(telegram_id, video_id)] = {"note": note, "ver": ver}
        return ver

    async def get_prev_note(self, telegram_id, video_id):
        entry = self.prev.get((telegram_id, video_id))
        return dict(entry) if entry else None


@pytest.fixture(scope="session")
def compose():
    return yaml.safe_load(read("docker-compose.yml"))


@pytest.fixture(scope="session")
def override():
    return yaml.safe_load(read("docker-compose.override.yml"))


# The fixtures below import lazily, so that unit tests need neither Postgres nor httpx.


def _patch_settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "api_key", "test-key")
    monkeypatch.setattr(settings, "allowed_user_ids", [111, 222, 333, 444, 555])
    monkeypatch.setattr(settings, "api_rate_limit", 10)
    # Many tests send wrong keys; the throttle has its own tests with the real limit.
    monkeypatch.setattr(settings, "auth_fail_limit", 1000)


def _app_and_deps():
    from app.api import deps
    from app.api.main import app

    return app, deps


@pytest.fixture
def api_nodb(monkeypatch):
    """Yield an API client with fake dependencies and a session that must never be used."""
    from api_support import Api

    _patch_settings(monkeypatch)
    app, deps = _app_and_deps()
    yield Api(app, deps)
    app.dependency_overrides.clear()


@pytest.fixture(scope="session")
def api_dburl():
    """Yield the URL of a throwaway migrated database, never the dev one."""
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
    """Yield an API client on the throwaway database, truncating the tables before and after."""
    from api_support import Api
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    _patch_settings(monkeypatch)
    app, deps = _app_and_deps()
    sync = create_engine(api_dburl.update_query_dict({"connect_timeout": "2"}))
    # NullPool is needed because each request runs in its own event loop.
    aeng = create_async_engine(api_dburl.set(drivername="postgresql+asyncpg"), poolclass=NullPool)
    a = Api(app, deps, engine=aeng, sync_engine=sync)
    a.reset()
    yield a
    a.reset()
    app.dependency_overrides.clear()
    sync.dispose()
