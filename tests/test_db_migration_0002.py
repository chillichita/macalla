"""Step 1.3 live checks (A29): migration 0002 adds video_tags.removed. Needs Postgres; uses a throwaway database.
Fixtures dburl/cfg/engine/s are reused from test_db_migration (each module gets its own throwaway database)."""
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from test_db_migration import cfg, dburl, engine, hsh, s, user  # noqa: F401  (fixtures)
from app.db.models import Video

pytestmark = pytest.mark.docker


def removed_column(engine):
    with engine.connect() as c:
        return c.execute(text(
            "select data_type, is_nullable, column_default from information_schema.columns "
            "where table_name='video_tags' and column_name='removed'"
        )).first()


def test_head_has_removed_boolean_not_null_default_false(engine):
    dt, nullable, default = removed_column(engine)
    assert dt == "boolean" and nullable == "NO" and "false" in default.lower()


def test_insert_without_removed_gets_false(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    tid = s.execute(text("insert into tags(user_id,name) values (:u,'t') returning id"), {"u": a.id}).scalar()
    s.execute(text("insert into video_tags(video_id,tag_id,origin) values (:v,:t,'ai')"), {"v": v.id, "t": tid})
    assert s.execute(text("select removed from video_tags")).scalar() is False


def test_removed_null_is_rejected(s):
    a = user(s)
    v = Video(user_id=a.id, url_hash=hsh(), url="u")
    s.add(v)
    s.flush()
    tid = s.execute(text("insert into tags(user_id,name) values (:u,'t') returning id"), {"u": a.id}).scalar()
    with pytest.raises(DBAPIError):
        s.execute(text("insert into video_tags(video_id,tag_id,origin,removed) values (:v,:t,'ai',null)"), {"v": v.id, "t": tid})


def test_downgrade_to_0001_drops_removed_and_upgrade_restores_it(cfg, engine):
    # explicit revision: "-1" now lands on 0002 (head is 0003 since step 1.5-B)
    try:
        command.downgrade(cfg, "0001")
        assert removed_column(engine) is None
    finally:
        command.upgrade(cfg, "head")
    assert removed_column(engine) is not None


def test_upgrade_keeps_existing_video_tag_rows_with_removed_false(cfg, engine):
    try:
        command.downgrade(cfg, "0001")
        with engine.begin() as c:
            uid = c.execute(text("insert into users(telegram_id) values (77) returning id")).scalar()
            vid = c.execute(text("insert into videos(user_id,url_hash,url) values (:u,:h,'u') returning id"), {"u": uid, "h": "c" * 64}).scalar()
            tid = c.execute(text("insert into tags(user_id,name) values (:u,'old') returning id"), {"u": uid}).scalar()
            c.execute(text("insert into video_tags values (:v,:t,'ai')"), {"v": vid, "t": tid})
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            assert c.execute(text("select removed from video_tags")).scalar() is False
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as c:
            c.execute(text("TRUNCATE users CASCADE"))
