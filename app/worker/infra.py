"""Redis helpers of the worker: lock per video and shared pause between downloads (step 1.4-B)."""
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
    # user_id in the key: the row is unique per (user_id, url_hash); another user's job for the same link must not be skipped
    # short TTL so a killed process frees the video soon; thread_local=False: the heartbeat thread renews it
    return Lock(r, f"macalla:lock:{user_id}:{url_hash}", timeout=60, blocking=False, thread_local=False)


def pace_download(r=None, sleep=time.sleep, uniform=random.uniform) -> None:
    """Waits until no other download started within its random pause (3-10 s), then claims the next pause."""
    r = r or get_redis()
    deadline = time.monotonic() + settings.download_delay_max + 5  # a stuck key must not block forever
    while True:
        pause = uniform(settings.download_delay_min, settings.download_delay_max)
        if r.set(PACE_KEY, 1, ex=math.ceil(pause), nx=True) or time.monotonic() >= deadline:
            return
        sleep(0.5)


EVENT_VERSION = "1"


def publish_event(r, video_id: int, user_id: int, telegram_id: int, status: str, error_reason: str | None) -> None:
    """Final status of a video for the bot. No URL or text: the bot fetches the card from the API."""
    r.xadd(settings.events_stream, {
        "schema_version": EVENT_VERSION, "event": "video_finished", "video_id": str(video_id), "user_id": str(user_id),
        "telegram_id": str(telegram_id), "status": status, "error_reason": error_reason or ""},
        maxlen=settings.events_maxlen, approximate=True)
