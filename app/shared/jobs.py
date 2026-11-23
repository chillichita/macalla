from rq import Retry

from app.config import settings

JOB = "app.worker.tasks.process_video"  # by name: the API image does not import worker dependencies


def retry_policy() -> Retry:
    return Retry(max=len(settings.job_retry_intervals), interval=settings.job_retry_intervals)


def enqueue_video(queue, video_id: int) -> None:
    queue.enqueue(JOB, video_id, job_timeout=settings.job_timeout, retry=retry_policy())
