import logging
from datetime import timedelta

from rq import Queue
from sqlalchemy import func, update

from app.config import settings
from app.db.models import Video
from app.db.session import get_sync_sessionmaker
from app.shared.jobs import enqueue_video
from app.worker.infra import get_redis

# Not __name__, which is "__main__" when the module is run.
log = logging.getLogger("app.worker.requeue")
STALE_MARGIN = 600
# This many requeues of a 'processing' row are allowed within REQUEUE_TTL, because such a job started and died.
MAX_REQUEUES = 2
REQUEUE_TTL = 86400


def stale_after() -> int:
    # A row younger than the last attempt plus the longest backoff and the queue wait may still have a live job.
    return settings.job_timeout + max(settings.job_retry_intervals, default=0) + STALE_MARGIN


def requeue_stale(queue=None) -> int:
    """Queue stale unfinished rows again, mark repeatedly dying ones as error, and return the number queued."""
    r = get_redis()
    queue = queue or Queue(settings.queue_name, connection=r)
    Session = get_sync_sessionmaker()
    # One UPDATE picks and marks the rows, so that concurrent worker starts do not queue a row twice.
    with Session.begin() as s:
        rows = s.execute(
            update(Video)
            .where(Video.status.in_(("pending", "processing")),
                   Video.updated_at < func.now() - timedelta(seconds=stale_after()))
            .values(updated_at=func.now()).returning(Video.id, Video.status)).all()
    done = 0
    for vid, status in rows:
        try:
            # A 'pending' row has no attempt running (not started or waiting for a retry), so it is not counted.
            if status == "processing":
                key = f"macalla:requeue:{vid}"
                returns = r.incr(key)
                r.expire(key, REQUEUE_TTL)
                # The job keeps killing the worker; no event is published, so the bot's sweep sends the card.
                if returns > MAX_REQUEUES:
                    with Session.begin() as s:
                        s.execute(update(Video).where(Video.id == vid, Video.status == "processing")
                                  .values(status="error", error_reason="internal_error"))
                    log.warning("video %s given up after %s requeues", vid, MAX_REQUEUES)
                    # A manual retry must start with a fresh count.
                    r.delete(key)
                    continue
            enqueue_video(queue, vid)
            done += 1
        except Exception as e:
            log.warning("requeue of video %s failed: %s", vid, type(e).__name__)
    return done


if __name__ == "__main__":
    log.info("requeued %s stale videos", requeue_stale())
