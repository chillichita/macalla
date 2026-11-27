import math
import random
import time

from redis import Redis
from redis.lock import Lock

from app.config import settings

PACE_KEY = "macalla:pace"


def get_redis() -> Redis:
    return Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=5)


def video_lock(r, user_id: int, url_hash: str) -> Lock:
    # The key includes user_id because rows are unique per user: another user's job for the link must not be skipped.
    key = f"macalla:lock:{user_id}:{url_hash}"
    # The short TTL frees the video soon after a kill; thread_local=False lets the heartbeat thread renew the lock.
    return Lock(r, key, timeout=60, blocking=False, thread_local=False)


def pace_download(r=None, sleep=time.sleep, uniform=random.uniform) -> None:
    """Block until the shared download pause is free and claim a new one, giving up the wait after a deadline."""
    r = r or get_redis()
    # A stuck key must not block forever.
    deadline = time.monotonic() + settings.download_delay_max + 5
    while True:
        pause = uniform(settings.download_delay_min, settings.download_delay_max)
        if r.set(PACE_KEY, 1, ex=math.ceil(pause), nx=True) or time.monotonic() >= deadline:
            return
        sleep(0.5)


EVENT_VERSION = "1"


def publish_event(r, video_id: int, user_id: int, telegram_id: int, status: str, error_reason: str | None) -> None:
    """Add the final status to the event stream, without any URL or text of the video."""
    r.xadd(settings.events_stream, {
        "schema_version": EVENT_VERSION, "event": "video_finished", "video_id": str(video_id), "user_id": str(user_id),
        "telegram_id": str(telegram_id), "status": status, "error_reason": error_reason or ""},
        maxlen=settings.events_maxlen, approximate=True)
