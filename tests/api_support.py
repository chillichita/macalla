"""Helpers for step 1.3 API tests: fakes for Redis/RQ/resolver and a small sync facade over the ASGI app.
Dependencies are replaced through app.dependency_overrides (get_resolver, get_queue, get_redis, get_session)."""
import asyncio
import hashlib
import itertools
from types import SimpleNamespace

import redis.exceptions
from sqlalchemy import text

KEY = "test-key"
VIDEO_ID = "7300000000000000001"
FULL = f"https://www.tiktok.com/@alice/video/{VIDEO_ID}"
SHORT = "https://vm.tiktok.com/ZMabc123/"
TG_A, TG_B = 111, 222
ALLOWED = [111, 222, 333, 444, 555]

_counter = itertools.count(1)
_NO_BODY = object()


def vid_url(n: int, user: str = "alice") -> str:
    return f"https://www.tiktok.com/@{user}/video/{7300000000000000000 + n + 100}"


class Both(int):
    """int that can also be awaited, so the fake works for sync and asyncio redis clients."""

    def __await__(self):
        async def _():
            return self

        return _().__await__()


class FakeRedis:
    """Supports only incr/expire/ttl. The window suffix (last ':' segment of the key) is ignored so a minute rollover cannot flake."""

    def __init__(self):
        self.counts: dict[str, int] = {}
        self.down = False

    def _chk(self):
        if self.down:
            raise redis.exceptions.ConnectionError("redis-secret-host:6379 refused")

    def incr(self, key, amount=1):
        self._chk()
        k = key.rsplit(":", 1)[0]
        self.counts[k] = self.counts.get(k, 0) + amount
        return Both(self.counts[k])

    def expire(self, key, seconds, *a, **kw):
        self._chk()
        return Both(1)

    def ttl(self, key):
        self._chk()
        return Both(30)

    def total(self) -> int:
        return sum(self.counts.values())


class FakeQueue:
    """Records enqueue(func, *args, **kwargs); `fail` makes it raise like an unreachable Redis.
    `fail_after_write`: the job is recorded, the callback (a worker taking it) runs, then the reply is lost."""

    def __init__(self):
        self.jobs: list[tuple] = []
        self.fail = False
        self.fail_after_write = None

    def enqueue(self, func, *args, **kwargs):
        if self.fail:
            raise redis.exceptions.ConnectionError("queue-secret-host:6379 refused")
        self.jobs.append((func, args, kwargs))
        if self.fail_after_write:
            self.fail_after_write(args[0])
            raise redis.exceptions.TimeoutError("queue-secret-host:6379 timed out")
        return SimpleNamespace(id="job-%d" % len(self.jobs))

    def video_ids(self) -> list[int]:
        return [args[0] if args else kwargs.get("video_id") for _f, args, kwargs in self.jobs]


class FakeResolver:
    """Replaces resolve_short_link: maps short url -> final url, or raises the configured exception."""

    def __init__(self):
        self.mapping: dict[str, object] = {}
        self.calls: list[str] = []

    def __call__(self, url):
        self.calls.append(url)
        r = self.mapping[url]
        if isinstance(r, BaseException):
            raise r
        return r


class Api:
    def __init__(self, app, deps, engine=None, sync_engine=None):
        self.app, self.deps = app, deps
        self.redis, self.queue, self.resolver = FakeRedis(), FakeQueue(), FakeResolver()
        self.resolver.mapping[SHORT] = FULL
        self.sync = sync_engine
        self._sm = None
        if engine is not None:
            from sqlalchemy.ext.asyncio import async_sessionmaker

            self._sm = async_sessionmaker(engine, expire_on_commit=False)
        ov = app.dependency_overrides
        ov[deps.get_resolver] = lambda: self.resolver
        ov[deps.get_queue] = lambda: self.queue
        ov[deps.get_redis] = lambda: self.redis
        ov[deps.get_session] = self._session

    async def _session(self):
        if self._sm is None:  # no-DB tests: a rejected request must never reach the database
            yield SimpleNamespace()
            return
        async with self._sm() as s:
            yield s

    # --- HTTP -------------------------------------------------------------
    @staticmethod
    def _headers(tg, key, headers):
        h = {}
        if key is not None:
            h["X-Api-Key"] = key
        if tg is not None:
            h["X-Telegram-Id"] = str(tg)
        h.update(headers or {})
        return h

    async def _one(self, client, method, path, tg, key, headers, kw):
        return await client.request(method, path, headers=self._headers(tg, key, headers), **kw)

    def _client(self):
        import httpx

        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    def request(self, method, path, *, tg=TG_A, key=KEY, headers=None, **kw):
        async def go():
            async with self._client() as c:
                return await self._one(c, method, path, tg, key, headers, kw)

        return asyncio.run(go())

    def gather(self, specs):
        """specs: list of (method, path, kwargs) sent concurrently over one client; kwargs may hold tg/key/json/params."""

        async def go():
            async with self._client() as c:
                tasks = []
                for method, path, kw in specs:
                    kw = dict(kw)
                    tg, key = kw.pop("tg", TG_A), kw.pop("key", KEY)
                    tasks.append(self._one(c, method, path, tg, key, None, kw))
                return await asyncio.gather(*tasks)

        return asyncio.run(go())

    def post_link(self, url=FULL, *, body=_NO_BODY, **kw):
        return self.request("POST", "/api/links", json={"url": url} if body is _NO_BODY else body, **kw)

    # --- DB ---------------------------------------------------------------
    def sql(self, q, **p):
        with self.sync.begin() as c:
            r = c.execute(text(q), p)
            return r.fetchall() if r.returns_rows else None

    def user_id(self, tg):
        self.sql("insert into users(telegram_id) values (:t) on conflict (telegram_id) do nothing", t=tg)
        return self.sql("select id from users where telegram_id=:t", t=tg)[0][0]

    def seed_video(self, tg=TG_A, *, status="done", **cols):
        n = next(_counter)
        cols.setdefault("url_hash", hashlib.sha256(f"seed{n}".encode()).hexdigest())
        cols.setdefault("url", f"https://www.tiktok.com/@seed/video/{n}")
        cols["user_id"], cols["status"] = self.user_id(tg), status
        names = ", ".join(cols)
        vals = ", ".join(f":{k}" for k in cols)
        return self.sql(f"insert into videos({names}) values ({vals}) returning id", **cols)[0][0]

    def seed_tag(self, video_id, name, origin="user", removed=False):
        uid = self.sql("select user_id from videos where id=:v", v=video_id)[0][0]
        self.sql("insert into tags(user_id,name) values (:u,:n) on conflict (user_id,name) do nothing", u=uid, n=name)
        tid = self.sql("select id from tags where user_id=:u and name=:n", u=uid, n=name)[0][0]
        self.sql(
            "insert into video_tags(video_id,tag_id,origin,removed) values (:v,:t,:o,:r)",
            v=video_id, t=tid, o=origin, r=removed,
        )

    def link_rows(self, video_id):
        """[(name, origin, removed)] sorted by name."""
        return [
            tuple(r)
            for r in self.sql(
                "select t.name, vt.origin, vt.removed from video_tags vt join tags t on t.id=vt.tag_id "
                "where vt.video_id=:v order by t.name",
                v=video_id,
            )
        ]

    def video_row(self, video_id):
        """(status, error_reason, user_note, ai_summary, edited_by_user, url) or None."""
        r = self.sql(
            "select status, error_reason, user_note, ai_summary, edited_by_user, url from videos where id=:v", v=video_id
        )
        return tuple(r[0]) if r else None

    def count(self, table, where="true", **p):
        return self.sql(f"select count(*) from {table} where {where}", **p)[0][0]

    def reset(self):
        self.sql("TRUNCATE users CASCADE")
