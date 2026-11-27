from rq import Retry

from app.config import settings

# The job is addressed by name because the API image has no worker dependencies.
JOB = "app.worker.tasks.process_video"


def retry_policy() -> Retry:
    return Retry(max=len(settings.job_retry_intervals), interval=settings.job_retry_intervals)


def enqueue_video(queue, video_id: int) -> None:
    queue.enqueue(JOB, video_id, job_timeout=settings.job_timeout, retry=retry_policy())
