"""On worker start and every 10 min: queue again rows that have no live job (API died between commit and enqueue, worker crashed)."""
import logging
from datetime import timedelta

from rq import Queue
from sqlalchemy import func, update

from app.config import settings
from app.db.models import Video
from app.db.session import get_sync_sessionmaker
from app.shared.jobs import enqueue_video
from app.worker.infra import get_redis

log = logging.getLogger(__name__)
STALE_MARGIN = 600
MAX_REQUEUES = 2  # of a 'processing' row within REQUEUE_TTL: such a job started and died
REQUEUE_TTL = 86400


def stale_after() -> int:
    # last attempt (job_timeout) plus the longest RQ backoff wait plus a queue-wait margin: a younger row may still have a live job
    return settings.job_timeout + max(settings.job_retry_intervals, default=0) + STALE_MARGIN


def requeue_stale(queue=None) -> int:
    r = get_redis()
    queue = queue or Queue(settings.queue_name, connection=r)
    Session = get_sync_sessionmaker()
    # one UPDATE picks and marks: concurrent worker starts do not queue the same row twice
    with Session.begin() as s:
        rows = s.execute(
            update(Video)
            .where(Video.status.in_(("pending", "processing")),
                   Video.updated_at < func.now() - timedelta(seconds=stale_after()))
            .values(updated_at=func.now()).returning(Video.id, Video.status)).all()
    done = 0
    for vid, status in rows:
        try:
            if status == "processing":  # 'pending' never started, so it is not counted
                key = f"macalla:requeue:{vid}"
                returns = r.incr(key)
                r.expire(key, REQUEUE_TTL)
                if returns > MAX_REQUEUES:  # it keeps killing the worker; the bot's sweep sends the card
                    with Session.begin() as s:
                        s.execute(update(Video).where(Video.id == vid, Video.status == "processing")
                                  .values(status="error", error_reason="internal_error"))
                    log.warning("video %s given up after %s requeues", vid, MAX_REQUEUES)
                    continue
            enqueue_video(queue, vid)
            done += 1
        except Exception as e:
            log.warning("requeue of video %s failed: %s", vid, type(e).__name__)
    return done


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    log.info("requeued %s stale videos", requeue_stale())
