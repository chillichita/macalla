import asyncio

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Base, User, Video
from integration.test_db_migration_0006 import index_def


def hsh(c="a"):
    return c * 64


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
    s.add(Video(user_id=b.id, url_hash=hsh(), url="https://vm.tiktok.com/x"))
    s.flush()
    s.add(Video(user_id=a.id, url_hash=hsh(), url="https://vm.tiktok.com/x"))
    with pytest.raises(IntegrityError):
        s.flush()


@pytest.mark.parametrize("status", ["pending", "processing", "done", "error"])
def test_valid_statuses_accepted(s, status):
    a = user(s)
    s.add(Video(user_id=a.id, url_hash=hsh(), url="u", status=status))
    s.flush()


@pytest.mark.parametrize("status", ["Done", "bogus", ""])
def test_invalid_status_rejected(s, status):
    a = user(s)
    s.add(Video(user_id=a.id, url_hash=hsh(), url="u", status=status))
    with pytest.raises(DBAPIError):
        s.flush()


@pytest.mark.parametrize("n", [63, 65])
def test_url_hash_must_be_64_chars(s, n):
    a = user(s)
    s.add(Video(user_id=a.id, url_hash="a" * n, url="u"))
    with pytest.raises(DBAPIError):
        s.flush()


def test_updated_at_moves_on_update(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    # now() is the transaction start, so the update needs a new transaction.
    s.commit()
    v.title = "changed"
    s.commit()
    s.refresh(v)
    assert v.updated_at > v.created_at


def test_defaults(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    s.refresh(v)
    s.refresh(a)
    assert v.status == "pending" and v.retry_count == 0 and v.edited_by_user is False
    assert a.language is None and v.created_at is not None
    assert a.transcription_preset == "economy"
    # Telegram ids can exceed int32.
    big = User(telegram_id=9_000_000_000)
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


@pytest.mark.parametrize("origin", ["ai", "user"])
def test_valid_tag_origins_accepted(s, origin):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    tid = s.execute(text("insert into tags(user_id,name) values (:u,'t') returning id"), {"u": a.id}).scalar()
    s.execute(text("insert into video_tags values (:v,:t,:o)"), {"v": v.id, "t": tid, "o": origin})


def test_invalid_tag_origin_rejected(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    tid = s.execute(text("insert into tags(user_id,name) values (:u,'t') returning id"), {"u": a.id}).scalar()
    with pytest.raises(IntegrityError):
        s.execute(text("insert into video_tags values (:v,:t,'robot')"), {"v": v.id, "t": tid})


def test_search_uses_the_vector_index(s):
    s.execute(text("SET LOCAL enable_seqscan = off"))
    q = "EXPLAIN SELECT id FROM videos WHERE search_vector @@ to_tsquery('simple', 'привет:*')"
    plan = "\n".join(r[0] for r in s.execute(text(q)))
    assert "ix_videos_search_vector" in plan and "Seq Scan" not in plan, plan


def test_search_index_definition(s):
    d = s.execute(text("select indexdef from pg_indexes where indexname = 'ix_videos_search_vector'")).scalar().lower()
    assert "using gin" in d and "(search_vector)" in d
    expr = s.execute(text("select generation_expression from information_schema.columns"
                          " where table_name = 'videos' and column_name = 'search_vector'")).scalar()
    for col in ("title", "ai_title", "author", "transcript", "ai_summary", "user_note"):
        assert col in expr


def test_migration_0013_downgrade_brings_back_the_trigram_index(cfg, engine):
    try:
        command.downgrade(cfg, "0012")
        old = index_def(engine)
        with engine.connect() as c:
            gone = c.execute(text("select count(*) from information_schema.columns"
                                  " where table_name = 'videos' and column_name = 'search_vector'")).scalar_one()
    finally:
        command.upgrade(cfg, "head")

    assert "gin_trgm_ops" in old and "Based on speech" in old and gone == 0


def test_sync_and_async_sessions_work(dburl, engine, monkeypatch):
    import app.db.session as sess

    # PGCONNECT_TIMEOUT reaches only libpq connections; see fast() in conftest.py.
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "2")
    u = dburl.render_as_string(hide_password=False)
    # The sync factory must adapt an API-style URL.
    monkeypatch.setattr(sess.settings, "db_url", u.replace("+psycopg", "+asyncpg"))
    sess.get_sync_sessionmaker.cache_clear()
    sess.get_async_sessionmaker.cache_clear()
    try:
        _check_sessions(sess, engine)
    # Cached engines must not outlive the throwaway database.
    finally:
        sess.get_sync_sessionmaker.cache_clear()
        sess.get_async_sessionmaker.cache_clear()


def _check_sessions(sess, engine):
    async def jit() -> str:
        async with sess.get_async_sessionmaker()() as s:
            shown = await s.scalar(text("SHOW jit"))
        await sess.get_async_sessionmaker().kw["bind"].dispose()
        return shown

    assert asyncio.run(jit()) == "off"
    sess.get_async_sessionmaker.cache_clear()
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
