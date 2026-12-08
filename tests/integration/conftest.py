import hashlib
import itertools
import uuid

import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import settings

TG_A, TG_B = 111, 222
_n = itertools.count(1)


def fast(u):
    # Docker Desktop on Windows stalls every new connection until connect_timeout, then retries at once: cap it at libpq's minimum.
    return u.update_query_dict({"connect_timeout": "2"})


@pytest.fixture(scope="module")
def dburl():
    base = make_url(settings.db_url).set(drivername="postgresql+psycopg")
    admin = create_engine(fast(base.set(database="postgres")), isolation_level="AUTOCOMMIT")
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
    c.set_main_option("sqlalchemy.url", fast(dburl).render_as_string(hide_password=False).replace("%", "%%"))
    return c


@pytest.fixture(scope="module")
def engine(dburl, cfg):
    command.upgrade(cfg, "head")
    e = create_engine(fast(dburl))
    yield e
    e.dispose()


@pytest.fixture
def s(engine):
    with Session(engine) as session:
        yield session
        session.rollback()
        session.execute(text("TRUNCATE users RESTART IDENTITY CASCADE"))
        session.commit()


class Db:
    def __init__(self, eng):
        self.eng = eng

    def sql(self, q, **p):
        with self.eng.begin() as c:
            r = c.execute(text(q), p)
            return [tuple(x) for x in r.fetchall()] if r.returns_rows else None

    def row(self, vid):
        with self.eng.begin() as c:
            m = c.execute(text("select * from videos where id=:v"), {"v": vid}).mappings().first()
            return dict(m) if m else None

    def user(self, tg):
        self.sql("insert into users(telegram_id) values (:t) on conflict (telegram_id) do nothing", t=tg)
        return self.sql("select id from users where telegram_id=:t", t=tg)[0][0]

    def video(self, tg=TG_A, status="pending", **cols):
        n = next(_n)
        cols.setdefault("url_hash", hashlib.sha256(f"w{n}".encode()).hexdigest())
        cols.setdefault("url", f"https://www.tiktok.com/@u/video/{7300000000000000000 + n}")
        cols["user_id"], cols["status"] = self.user(tg), status
        # A test that picks the id gets the same number, so that it can name the video by either.
        if "id" in cols:
            self.sql("update users set last_video_number=:n where id=:u", n=cols["id"] - 1, u=cols["user_id"])
        names, vals = ", ".join(cols), ", ".join(f":{k}" for k in cols)
        return self.sql(f"insert into videos({names}) values ({vals}) returning id", **cols)[0][0]

    def tag(self, vid, name, origin="user", removed=False):
        uid = self.sql("select user_id from videos where id=:v", v=vid)[0][0]
        self.sql("insert into tags(user_id,name) values (:u,:n) on conflict (user_id,name) do nothing", u=uid, n=name)
        tid = self.sql("select id from tags where user_id=:u and name=:n", u=uid, n=name)[0][0]
        self.sql(
            "insert into video_tags(video_id,tag_id,origin,removed) values (:v,:t,:o,:r)", v=vid, t=tid, o=origin, r=removed
        )

    def links(self, vid):
        return self.sql(
            "select t.name, vt.origin, vt.removed from video_tags vt join tags t on t.id=vt.tag_id "
            "where vt.video_id=:v order by t.name",
            v=vid,
        )

    def active(self, vid):
        return self.sql("select count(*) from video_tags where video_id=:v and not removed", v=vid)[0][0]


@pytest.fixture
def db(api_dburl, monkeypatch):
    """Yield a throwaway migrated database, with the cached sync sessionmaker rebuilt on it."""
    from app.db.session import get_sync_sessionmaker

    monkeypatch.setattr(settings, "db_url", api_dburl.render_as_string(hide_password=False))
    get_sync_sessionmaker.cache_clear()
    eng = create_engine(api_dburl.update_query_dict({"connect_timeout": "2"}))
    d = Db(eng)
    d.sql("TRUNCATE users RESTART IDENTITY CASCADE")
    yield d
    d.sql("TRUNCATE users RESTART IDENTITY CASCADE")
    eng.dispose()
    # A dropped sessionmaker keeps its pooled connections open, and the suite then runs out of them.
    if get_sync_sessionmaker.cache_info().currsize:
        get_sync_sessionmaker().kw["bind"].dispose()
    get_sync_sessionmaker.cache_clear()
