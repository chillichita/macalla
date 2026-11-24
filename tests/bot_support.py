"""Fakes shared by step 1.5-B bot tests: Redis Stream consumer group, aiogram Bot, bot ApiClient. No network."""
import asyncio

from app.bot.api_client import BotApiError

NOW = 1_700_000_000.0  # seconds; stream ids are "<ms>-<seq>"
ALLOWED = 111
STRANGER = 999


def eid(seq=0, ts=NOW) -> str:
    return f"{int(ts * 1000)}-{seq}"


def fields(video_id=1, telegram_id=ALLOWED, status="done", error_reason="", **over) -> dict:
    f = {
        "schema_version": "1",
        "event": "video_finished",
        "video_id": str(video_id),
        "user_id": "7",
        "telegram_id": str(telegram_id),
        "status": status,
        "error_reason": error_reason,
    }
    f.update(over)
    return {k: v for k, v in f.items() if v is not None}


def make_video(id_=1, status="done", **over) -> dict:
    v = {
        "id": id_, "url": f"https://www.tiktok.com/@a/video/{id_}", "status": status, "error_reason": None,
        "title": "Title", "author": "Author", "duration_sec": 65, "transcript": None, "ai_summary": "Summary",
        "ai_tags": ["ai1"], "user_tags": ["u1"], "user_note": None, "edited_by_user": False,
        "created_at": "2025-01-01T00:00:00Z", "notified_at": None,
    }
    v.update(over)
    return v


def api_error(code, status=422, retry_after=None):
    return BotApiError(status=status, code=code, retry_after=retry_after)


def run_until_cancel(coro):
    """Run a never-ending coroutine; the fakes end it with CancelledError. Returns normally whether it returns or raises Cancelled."""

    async def go():
        try:
            await coro
        except asyncio.CancelledError:
            pass

    asyncio.run(go())


class FakeApi:
    """Stores videos with notified_at like the real API; records every call as (name, telegram_id, video_id|None)."""

    def __init__(self):
        self.videos: dict[int, dict] = {}
        self.owner: dict[int, int] = {}
        self.get_errors: dict[int, Exception] = {}
        self.list_errors: dict[int, Exception] = {}
        self.mark_error: Exception | None = None
        self.on_list = None  # called after list_unnotified built its snapshot
        self.calls: list[tuple] = []

    def add(self, tg, video):
        self.videos[video["id"]] = video
        self.owner[video["id"]] = tg
        return video

    def names(self, name):
        return [c for c in self.calls if c[0] == name]

    async def get_video(self, telegram_id, video_id):
        self.calls.append(("get_video", telegram_id, video_id))
        if video_id in self.get_errors:
            raise self.get_errors[video_id]
        if self.owner.get(video_id) != telegram_id:
            raise api_error("not_found", 404)
        return dict(self.videos[video_id])

    async def list_unnotified(self, telegram_id, limit=100):
        self.calls.append(("list_unnotified", telegram_id, None))
        if telegram_id in self.list_errors:
            raise self.list_errors[telegram_id]
        items = [
            dict(v) for i, v in self.videos.items()
            if self.owner[i] == telegram_id and v["status"] in ("done", "error") and v["notified_at"] is None
        ][:limit]
        if self.on_list:
            self.on_list()
        return {"items": items, "total": len(items)}

    async def mark_notified(self, telegram_id, video_id):
        self.calls.append(("mark_notified", telegram_id, video_id))
        if self.mark_error:
            raise self.mark_error
        v = self.videos.get(video_id)
        if v and self.owner[video_id] == telegram_id and v["status"] in ("done", "error") and v["notified_at"] is None:
            v["notified_at"] = "2025-01-02T00:00:00Z"


class FakeBot:
    """send_message records kwargs; `errors` is consumed one per call (None = success)."""

    def __init__(self, order=None, yield_on_send=False):
        self.sent: list[dict] = []
        self.errors: list[Exception | None] = []
        self.order = order if order is not None else []
        self.yield_on_send = yield_on_send

    async def send_message(self, **kw):
        if self.yield_on_send:
            await asyncio.sleep(0)  # lets a concurrent deliver() interleave
        self.order.append("send")
        err = self.errors.pop(0) if self.errors else None
        if err:
            raise err
        self.sent.append(kw)


class FakeRedis:
    """Consumer-group Redis: "0" re-reads delivered-but-unacked entries, ">" delivers new ones (redis-py reply shape)."""

    def __init__(self, order=None, max_reads=40):
        self.stream: list[tuple[str, dict]] = []
        self.seen: list[str] = []
        self.pending: list[str] = []
        self.acked: list[str] = []
        self.group_calls: list[tuple] = []
        self.group_error: Exception | None = None
        self.read_ids: list[str] = []
        self.errors: list[Exception] = []  # raised by the next xreadgroup calls
        self.on_read = None  # on_read(fake, read_id) before each read
        self.max_reads = max_reads
        self.order = order if order is not None else []
        self.closed = False

    def add(self, entry_id, f):
        self.stream.append((entry_id, f))

    async def xgroup_create(self, name, groupname, id="0", mkstream=False):
        self.group_calls.append((name, groupname, id, mkstream))
        if self.group_error:
            raise self.group_error

    async def xreadgroup(self, groupname, consumername, streams, count=None, block=None):
        (stream, rid), = streams.items()
        self.read_ids.append(rid)
        n = len(self.read_ids)
        if n > self.max_reads + 20:
            raise RuntimeError("runaway consume loop")
        if n > self.max_reads:
            raise asyncio.CancelledError
        if self.errors:
            raise self.errors.pop(0)
        if self.on_read:
            self.on_read(self, rid)
        if rid == "0":
            return [[stream, [e for e in self.stream if e[0] in self.pending]]]
        new = [e for e in self.stream if e[0] not in self.seen][: count or 1000]
        self.seen += [e[0] for e in new]
        self.pending += [e[0] for e in new]
        return [[stream, new]] if new else []

    async def xack(self, stream, group, *ids):
        self.order.append("ack")
        for i in ids:
            self.acked.append(i)
            if i in self.pending:
                self.pending.remove(i)
        return len(ids)

    async def aclose(self):
        self.closed = True


class Sleeper:
    """Fake sleep: records each pause, runs hooks[n](n) after the n-th, raises CancelledError after `limit` calls."""

    def __init__(self, limit=None):
        self.calls: list[float] = []
        self.limit = limit
        self.hooks: dict = {}

    async def __call__(self, seconds):
        self.calls.append(seconds)
        n = len(self.calls)
        if n in self.hooks:
            self.hooks[n]()
        if self.limit is not None and n >= self.limit:
            raise asyncio.CancelledError
