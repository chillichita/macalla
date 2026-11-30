from rq import Retry

from app.config import settings

# The job is addressed by name because the API image has no worker dependencies.
JOB = "app.worker.tasks.process_video"
ASK_JOB = "app.worker.ask.answer_question"
VOICE_JOB = "app.worker.voice.recognize"
# On top of the model call or the recognition, the time a job of the fast queue may spend on the rest.
FAST_MARGIN = 60


def retry_policy() -> Retry:
    return Retry(max=len(settings.job_retry_intervals), interval=settings.job_retry_intervals)


def enqueue_video(queue, video_id: int) -> None:
    queue.enqueue(JOB, video_id, job_timeout=settings.job_timeout, retry=retry_policy())


def enqueue_question(queue, question_id: int) -> None:
    # No retry, and a job left in the queue expires: the user stops waiting, so a late answer would be paid for nothing.
    queue.enqueue(ASK_JOB, question_id, ttl=settings.ask_queue_ttl, job_timeout=settings.ask_llm_timeout + FAST_MARGIN)


def enqueue_voice(queue, user_id: int, voice_id: str) -> None:
    queue.enqueue(VOICE_JOB, user_id, voice_id, ttl=settings.voice_queue_ttl,
                  job_timeout=settings.voice_transcribe_timeout + FAST_MARGIN)
