"""Step 1.2 live checks: need Postgres (docker compose up postgres -d). Run: python -m pytest -m docker
Uses a throwaway database, never the dev one."""
import asyncio
import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Base, User, Video
from conftest import ROOT

pytestmark = pytest.mark.docker

SEARCH = "(coalesce(transcript,'') || ' ' || coalesce(ai_summary,'') || ' ' || coalesce(user_note,''))"


def hsh(c="a"):
    return c * 64


@pytest.fixture(scope="module")
def dburl():
    base = make_url(settings.db_url).set(drivername="postgresql+psycopg")
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    name = f"macalla_test_{uuid.uuid4().hex[:8]}"
    try:
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as e:
        pytest.skip(f"Postgres not reachable: {type(e).__name__}")
    yield base.set(database=name)
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="module")
def cfg(dburl):
    c = Config(str(ROOT / "alembic.ini"))
    c.set_main_option("script_location", str(ROOT / "migrations"))
    c.set_main_option("sqlalchemy.url", dburl.render_as_string(hide_password=False).replace("%", "%%"))
    return c


@pytest.fixture(scope="module")
def engine(dburl, cfg):
    command.upgrade(cfg, "head")
    e = create_engine(dburl)
    yield e
    e.dispose()


@pytest.fixture
def s(engine):
    with Session(engine) as session:
        yield session
        session.rollback()
        session.execute(text("TRUNCATE users CASCADE"))
        session.commit()


def user(s, tg=1):
    u = User(telegram_id=tg)
    s.add(u)
    s.flush()
    return u


def test_upgrade_downgrade_upgrade(cfg, engine):
    with engine.connect() as c:
        exts = {r[0] for r in c.execute(text("select extname from pg_extension"))}
    assert {"vector", "pg_trgm"} <= exts
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def test_no_drift_between_models_and_migration(engine):
    with engine.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
    assert diff == []


def test_duplicate_url_hash_per_user_fails(s):
    a, b = user(s, 1), user(s, 2)
    s.add(Video(user_id=a.id, url_hash=hsh(), url="https://vm.tiktok.com/x"))
    s.flush()
    s.add(Video(user_id=b.id, url_hash=hsh(), url="https://vm.tiktok.com/x"))  # other user: allowed
    s.flush()
    s.add(Video(user_id=a.id, url_hash=hsh(), url="https://vm.tiktok.com/x"))
    with pytest.raises(IntegrityError):
        s.flush()


def test_bad_status_and_hash_length_fail(s):
    a = user(s)
    s.add(Video(user_id=a.id, url_hash=hsh(), url="u", status="bogus"))
    with pytest.raises(DBAPIError):
        s.flush()
    s.rollback()
    a = user(s)
    s.add(Video(user_id=a.id, url_hash="short", url="u"))
    with pytest.raises(DBAPIError):
        s.flush()


def test_defaults(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    s.refresh(v)
    s.refresh(a)
    assert v.status == "pending" and v.retry_count == 0 and v.edited_by_user is False
    assert a.language == "ru" and v.created_at is not None
    big = User(telegram_id=9_000_000_000)  # > int32
    s.add(big)
    s.flush()


def test_tags_unique_and_cascade(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    tid = s.execute(text("insert into tags(user_id,name) values (:u,'x') returning id"), {"u": a.id}).scalar()
    s.execute(text("insert into video_tags(video_id,tag_id,origin) values (:v,:t,'ai')"), {"v": v.id, "t": tid})
    with pytest.raises(IntegrityError):
        s.execute(text("insert into tags(user_id,name) values (:u,'x')"), {"u": a.id})
    s.rollback()
    a = user(s, 5)
    v = Video(user_id=a.id, url_hash=hsh("b"), url="u")
    s.add(v)
    s.flush()
    tid = s.execute(text("insert into tags(user_id,name) values (:u,'y') returning id"), {"u": a.id}).scalar()
    s.execute(text("insert into video_tags values (:v,:t,'user')"), {"v": v.id, "t": tid})
    s.execute(text("delete from users where id=:u"), {"u": a.id})
    for t in ("videos", "tags", "video_tags"):
        assert s.execute(text(f"select count(*) from {t}")).scalar() == 0


def test_search_uses_trigram_index(s):
    s.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(r[0] for r in s.execute(text(f"EXPLAIN SELECT id FROM videos WHERE {SEARCH} % 'привет'")))
    assert "Index Scan" in plan or "Bitmap Index Scan" in plan, plan
    assert "Seq Scan" not in plan, plan


def test_sync_and_async_sessions_work(dburl, engine, monkeypatch):
    import app.db.session as sess

    u = dburl.render_as_string(hide_password=False)
    monkeypatch.setattr(sess.settings, "db_url", u.replace("+psycopg", "+asyncpg"))  # API-style URL; sync factory must adapt
    sess.get_sync_sessionmaker.cache_clear()
    with sess.get_sync_sessionmaker()() as ss:
        ss.add(User(telegram_id=111))
        ss.commit()

    async def run():
        sess.get_async_sessionmaker.cache_clear()
        async with sess.get_async_sessionmaker()() as a:
            n = (await a.execute(text("select count(*) from users where telegram_id=111"))).scalar()
        await sess.get_async_sessionmaker().kw["bind"].dispose()
        return n

    assert asyncio.run(run()) == 1
    with Session(engine) as c:
        c.execute(text("TRUNCATE users CASCADE"))
        c.commit()
