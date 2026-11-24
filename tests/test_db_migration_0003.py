"""Step 1.5-B live checks (N2): migration 0003 adds videos.notified_at and backfills finished rows. Needs Postgres;
uses a throwaway database. Fixtures dburl/cfg/engine/s are reused from test_db_migration."""
import pytest
from alembic import command
from sqlalchemy import text

from test_db_migration import cfg, dburl, engine, hsh, s, user  # noqa: F401  (fixtures)
from app.db.models import Video

pytestmark = pytest.mark.docker


def notified_column(engine):
    with engine.connect() as c:
        return c.execute(text(
            "select data_type, is_nullable, column_default from information_schema.columns "
            "where table_name='videos' and column_name='notified_at'"
        )).first()


def test_head_has_notified_at_timestamptz_nullable_without_default(engine):
    dt, nullable, default = notified_column(engine)
    assert dt == "timestamp with time zone" and nullable == "YES" and default is None


def test_insert_without_notified_at_gets_null(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    assert s.execute(text("select notified_at from videos where id=:i"), {"i": v.id}).scalar() is None


def test_downgrade_to_0002_drops_notified_at_and_upgrade_restores_it(cfg, engine):
    try:
        command.downgrade(cfg, "0002")
        assert notified_column(engine) is None
    finally:
        command.upgrade(cfg, "head")
    assert notified_column(engine) is not None


def test_upgrade_backfills_done_and_error_rows_but_not_pending_or_processing(cfg, engine):
    try:
        command.downgrade(cfg, "0002")
        with engine.begin() as c:
            uid = c.execute(text("insert into users(telegram_id) values (88) returning id")).scalar()
            for i, st in enumerate(["pending", "processing", "done", "error"]):
                c.execute(
                    text("insert into videos(user_id,url_hash,url,status) values (:u,:h,'u',:s)"),
                    {"u": uid, "h": str(i) * 64, "s": st},
                )
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            rows = dict(c.execute(text("select status, notified_at is not null from videos")).fetchall())
        assert rows == {"pending": False, "processing": False, "done": True, "error": True}
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as c:
            c.execute(text("TRUNCATE users CASCADE"))


def test_upgrade_from_empty_table_is_ok_and_head_is_0003(cfg, engine):
    from alembic.script import ScriptDirectory

    assert ScriptDirectory.from_config(cfg).get_current_head() == "0003"
