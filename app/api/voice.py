"""Voice messages: check the size and the hourly limit, queue the recognition and hand out the text. Redis only."""

import asyncio
import json
import logging
import math
import time
import uuid

from fastapi import APIRouter, Depends, Request
from redis.exceptions import RedisError

from app.api.deps import current_user, get_ask_queue, get_redis
from app.api.errors import ApiError
from app.config import settings
from app.db.models import User
from app.shared.jobs import enqueue_voice
from app.shared.schemas import VoiceCreated, VoiceOut
from app.shared.voice import audio_key, result_key

log = logging.getLogger("macalla.api")
router = APIRouter()
HOUR = 3600


async def _body(request: Request) -> bytes:
    """Read the audio, stopping as soon as it is over the limit."""
    audio = bytearray()
    async for chunk in request.stream():
        audio += chunk
        if len(audio) > settings.voice_max_bytes:
            raise ApiError(413, "voice_too_large")
    if not audio:
        raise ApiError(422, "invalid_request")
    return bytes(audio)


def _limit_key(user_id: int) -> str:
    return f"rl:voice:{user_id}"


async def _count(r, user_id: int, voice_id: str) -> None:
    """Add this voice message to the user's last hour, or raise 429 if that is one too many."""
    key, now = _limit_key(user_id), time.time()
    # One transaction, so that concurrent requests cannot all see room for themselves.
    async with r.pipeline(transaction=True) as p:
        p.zremrangebyscore(key, "-inf", now - HOUR)
        p.zadd(key, {voice_id: now})
        p.zcard(key)
        p.zrange(key, 0, 0, withscores=True)
        p.expire(key, HOUR)
        _, _, count, oldest, _ = await p.execute()
    if count > settings.voice_hour_limit:
        await r.zrem(key, voice_id)
        wait = max(math.ceil(oldest[0][1] + HOUR - now), 1)
        raise ApiError(429, "voice_limit", headers={"Retry-After": str(wait)})


async def _forget(r, user_id: int, voice_id: str) -> None:
    try:
        await r.zrem(_limit_key(user_id), voice_id)
        await r.delete(audio_key(user_id, voice_id), result_key(user_id, voice_id))
    # The keys expire by themselves; the answer to the user matters more.
    except (RedisError, OSError) as e:
        log.warning("voice cleanup failed: %s", type(e).__name__)


@router.post("/api/voice", response_model=VoiceCreated, status_code=202)
async def create_voice(
    request: Request, user: User = Depends(current_user), r=Depends(get_redis), queue=Depends(get_ask_queue)
):
    audio = await _body(request)
    voice_id = uuid.uuid4().hex
    try:
        await _count(r, user.id, voice_id)
    except (RedisError, OSError):
        raise ApiError(503, "rate_limiter_unavailable")
    try:
        pending = json.dumps({"status": "pending", "text": None})
        await r.set(result_key(user.id, voice_id), pending, ex=settings.voice_result_ttl)
        await r.set(audio_key(user.id, voice_id), audio, ex=settings.voice_audio_ttl)
    except (RedisError, OSError):
        # Nothing was queued, so the slot of the hourly limit is given back.
        await _forget(r, user.id, voice_id)
        raise ApiError(503, "rate_limiter_unavailable")
    try:
        await asyncio.to_thread(enqueue_voice, queue, user.id, voice_id)
    except Exception as e:
        log.warning("enqueue failed for a voice message: %s", type(e).__name__)
        await _forget(r, user.id, voice_id)
        raise ApiError(503, "queue_unavailable")
    return VoiceCreated(id=voice_id)


@router.get("/api/voice/{voice_id}", response_model=VoiceOut)
async def get_voice(voice_id: str, user: User = Depends(current_user), r=Depends(get_redis)):
    try:
        raw = await r.get(result_key(user.id, voice_id))
    except (RedisError, OSError):
        raise ApiError(503, "rate_limiter_unavailable")
    if raw is None:
        raise ApiError(404, "not_found")
    return VoiceOut(**json.loads(raw))
