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

# A hung Redis must end in 503 instead of hanging the request.
REDIS_TIMEOUTS = {"socket_connect_timeout": 2, "socket_timeout": 5}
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


@cache
def get_ask_queue() -> Queue:
    return Queue(settings.ask_queue_name, connection=Redis.from_url(settings.redis_url, **REDIS_TIMEOUTS))


def get_resolver():
    return resolve_short_link


async def current_user(
    request: Request,
    x_api_key: str | None = Header(None),
    x_telegram_id: str | None = Header(None),
    s: AsyncSession = Depends(get_session),
) -> User:
    ip = request.client.host if request.client else "?"
    limit = settings.auth_fail_limit
    if limit and _auth_fails(ip) >= limit:
        raise ApiError(429, "rate_limited", headers={"Retry-After": str(60 - int(time.time()) % 60)})
    # Compare bytes, because compare_digest raises TypeError on a non-ASCII str.
    if not settings.api_key or not hmac.compare_digest((x_api_key or "").encode(), settings.api_key.encode()):
        if limit:
            _auth_fails(ip, 1)
        raise ApiError(401, "unauthorized")
    if not (x_telegram_id and x_telegram_id.isascii() and x_telegram_id.isdigit()) or int(x_telegram_id) <= 0:
        raise ApiError(400, "bad_telegram_id")
    tg = int(x_telegram_id)
    if tg not in settings.allowed_user_ids:
        raise ApiError(403, "forbidden")
    mine = select(User).where(User.telegram_id == tg)
    user = (await s.execute(mine)).scalar_one_or_none()
    # Insert only a new user: every attempted INSERT spends an id, even one that conflicts.
    if user is None:
        await s.execute(insert(User).values(telegram_id=tg).on_conflict_do_nothing(index_elements=["telegram_id"]))
        user = (await s.execute(mine)).scalar_one()
    await s.commit()
    return user


async def _count_request(r, name: str, limit: int) -> None:
    """Count one request in the current minute and raise 429 once there are more than limit."""
    key = f"rl:{name}:{int(time.time() // 60)}"
    try:
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, 60)
        retry = max(int(await r.ttl(key)), 1) if n > limit else 0
    except (RedisError, OSError):
        raise ApiError(503, "rate_limiter_unavailable")
    if retry:
        raise ApiError(429, "rate_limited", headers={"Retry-After": str(retry)})


async def rate_limited_user(user: User = Depends(current_user), r=Depends(get_redis)) -> User:
    await _count_request(r, f"links:{user.id}", settings.api_rate_limit)
    return user


async def ask_rate_limited_user(user: User = Depends(current_user), r=Depends(get_redis)) -> User:
    await _count_request(r, f"ask:{user.id}", settings.ask_rate_limit)
    return user
