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


def stale_after() -> int:
    # last attempt (job_timeout) plus the longest RQ backoff wait plus a queue-wait margin: a younger row may still have a live job
    return settings.job_timeout + max(settings.job_retry_intervals, default=0) + STALE_MARGIN


def requeue_stale(queue=None) -> int:
    queue = queue or Queue(settings.queue_name, connection=get_redis())
    # one UPDATE picks and marks: concurrent worker starts do not queue the same row twice
    with get_sync_sessionmaker().begin() as s:
        ids = list(s.scalars(
            update(Video)
            .where(Video.status.in_(("pending", "processing")),
                   Video.updated_at < func.now() - timedelta(seconds=stale_after()))
            .values(updated_at=func.now()).returning(Video.id)))
    done = 0
    for vid in ids:
        try:
            enqueue_video(queue, vid)
            done += 1
        except Exception as e:
            log.warning("requeue of video %s failed: %s", vid, type(e).__name__)
    return done


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    log.info("requeued %s stale videos", requeue_stale())
