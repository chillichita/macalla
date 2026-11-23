import hmac
import time
from functools import cache

import redis.asyncio
from fastapi import Depends, Header, Request
from redis import Redis
from redis.exceptions import RedisError
from rq import Queue
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.api.urls import resolve_short_link
from app.config import settings
from app.db.models import User
from app.db.session import get_async_sessionmaker

REDIS_TIMEOUTS = {"socket_connect_timeout": 2, "socket_timeout": 5}  # a hung Redis must end in 503, not hang the request
# shortcut: in-process counter of failed keys per client IP; resets on restart and is per worker process.
# Behind a tunnel every client shares the proxy's IP; move to Redis if the API runs with several workers.
_FAILS: dict[tuple[str, int], int] = {}


def _auth_fails(ip: str, add: int = 0) -> int:
    minute = int(time.time() // 60)
    for k in [k for k in _FAILS if k[1] != minute]:
        del _FAILS[k]
    _FAILS[ip, minute] = _FAILS.get((ip, minute), 0) + add
    return _FAILS[ip, minute]


async def get_session():
    async with get_async_sessionmaker()() as s:
        yield s


@cache
def get_redis() -> redis.asyncio.Redis:
    return redis.asyncio.Redis.from_url(settings.redis_url, **REDIS_TIMEOUTS)


@cache
def get_queue() -> Queue:
    return Queue(settings.queue_name, connection=Redis.from_url(settings.redis_url, **REDIS_TIMEOUTS))


def get_resolver():
    return resolve_short_link


async def current_user(
    request: Request,
    x_api_key: str | None = Header(None),
    x_telegram_id: str | None = Header(None),
    s: AsyncSession = Depends(get_session),
) -> User:
    ip = request.client.host if request.client else "?"
    limit = settings.auth_fail_limit  # 0 = off (API on 127.0.0.1); set it when the API is exposed
    if limit and _auth_fails(ip) >= limit:
        raise ApiError(429, "rate_limited", headers={"Retry-After": str(60 - int(time.time()) % 60)})
    # bytes: compare_digest raises TypeError on non-ASCII str
    if not settings.api_key or not hmac.compare_digest((x_api_key or "").encode(), settings.api_key.encode()):
        if limit:
            _auth_fails(ip, 1)
        raise ApiError(401, "unauthorized")
    if not (x_telegram_id and x_telegram_id.isascii() and x_telegram_id.isdigit()) or int(x_telegram_id) <= 0:
        raise ApiError(400, "bad_telegram_id")
    tg = int(x_telegram_id)
    if tg not in settings.allowed_user_ids:
        raise ApiError(403, "forbidden")
    await s.execute(insert(User).values(telegram_id=tg).on_conflict_do_nothing(index_elements=["telegram_id"]))
    user = (await s.execute(select(User).where(User.telegram_id == tg))).scalar_one()
    await s.commit()
    return user


async def rate_limited_user(user: User = Depends(current_user), r=Depends(get_redis)) -> User:
    # shortcut: fixed 60 s window, up to 2x the limit around a window edge; move to a sliding window if that matters
    key = f"rl:links:{user.id}:{int(time.time() // 60)}"
    try:
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, 60)
        retry = max(int(await r.ttl(key)), 1) if n > settings.api_rate_limit else 0
    except (RedisError, OSError):
        raise ApiError(503, "rate_limiter_unavailable")
    if retry:
        raise ApiError(429, "rate_limited", headers={"Retry-After": str(retry)})
    return user
