import logging
import threading
import time
from collections.abc import Callable

from redis.exceptions import LockError, RedisError
from rq import get_current_job
from rq.timeouts import JobTimeoutException
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Tag, User, Video, VideoTag
from app.db.session import get_sync_sessionmaker
from app.shared.logs import where
from app.shared.schemas import DEFAULT_LANGUAGE
from app.shared.tags import MAX_TAGS_PER_VIDEO
from app.worker.infra import (
    get_redis,
    pace_download,
    publish_event,
    publish_stage,
    video_lock,
)
from app.worker.pipeline import PipelineError, PipelineResult, run

log = logging.getLogger(__name__)
EXISTING_TAGS_MAX = 50
# This must stay well under the 60 s TTL of video_lock.
LOCK_RENEW_SEC = 20


def attach_ai_tags(session, video_id: int, user_id: int, names: list[str]) -> None:
    """Add AI tag links without touching existing ones, up to the limit of active tags per video."""
    room = MAX_TAGS_PER_VIDEO - session.scalar(
        select(func.count()).select_from(VideoTag).where(VideoTag.video_id == video_id, VideoTag.removed.is_(False)))
    for name in names:
        if room <= 0:
            break
        session.execute(insert(Tag).values(user_id=user_id, name=name).on_conflict_do_nothing(index_elements=["user_id", "name"]))
        tag_id = session.scalar(select(Tag.id).where(Tag.user_id == user_id, Tag.name == name))
        added = session.execute(
            insert(VideoTag).values(video_id=video_id, tag_id=tag_id, origin="ai").on_conflict_do_nothing().returning(VideoTag.tag_id))
        room -= 1 if added.first() else 0


def _processing(video_id: int):
    return (Video.id == video_id, Video.status == "processing")


def _keep_lock(lock, stop: threading.Event) -> None:
    while not stop.wait(LOCK_RENEW_SEC):
        try:
            lock.reacquire()
        # One failed renewal must not end the heartbeat.
        except RedisError as e:
            log.warning("video lock not renewed: %s", type(e).__name__)


def process_video(video_id: int) -> None:
    """Process the video under its lock; if the lock is busy, raise for an RQ retry or return when none is left."""
    with get_sync_sessionmaker().begin() as s:
        key = s.execute(select(Video.user_id, Video.url_hash, User.telegram_id, User.summary_language, Video.number)
                        .join(User, User.id == Video.user_id).where(Video.id == video_id)).first()
    if not key:
        return
    user_id, url_hash, telegram_id, summary_language, number = key
    r = get_redis()
    lock = video_lock(r, user_id, url_hash)
    if not lock.acquire():
        job = get_current_job()
        # The holder may be a killed process, and succeeding here would end the retry chain.
        if job and job.retries_left:
            raise LockError("video lock is busy")
        return
    stop = threading.Event()
    heartbeat = threading.Thread(target=_keep_lock, args=(lock, stop), daemon=True)
    heartbeat.start()

    timed: tuple[str, float] | None = None

    def end_stage() -> None:
        nonlocal timed
        if timed:
            log.info("video %s: %s took %.1f s", video_id, timed[0], time.monotonic() - timed[1])
        timed = None

    def announce(stage: str) -> None:
        nonlocal timed
        end_stage()
        timed = (stage, time.monotonic())
        try:
            publish_stage(r, number, user_id, telegram_id, stage)
        # The job's time limit may strike here and must still end the job.
        except JobTimeoutException:
            raise
        # A lost stage only leaves an older line on the screen.
        except Exception as e:
            log.warning("stage of video %s not published: %s", video_id, type(e).__name__)

    try:
        started = time.monotonic()
        final = _process(video_id, r, announce, summary_language or DEFAULT_LANGUAGE)
        end_stage()
        if final:
            status, reason = final
            outcome = f"error {reason}" if status == "error" else status
            log.info("video %s: %s in %.1f s", video_id, outcome, time.monotonic() - started)
        # Publish after the commit; a lost event must not change the job result.
        if final:
            try:
                publish_event(r, number, user_id, telegram_id, *final)
            except Exception as e:
                log.warning("event for video %s not published: %s", video_id, type(e).__name__)
    finally:
        stop.set()
        # No renewal may run after the release.
        heartbeat.join()
        try:
            lock.release()
        # The TTL may already have run out.
        except LockError:
            pass


def _process(video_id: int, r, announce: Callable[[str], None],
             summary_language: str) -> tuple[str, str | None] | None:
    Session = get_sync_sessionmaker()
    with Session.begin() as s:
        claimed = s.execute(
            update(Video).where(Video.id == video_id, Video.status.in_(("pending", "processing")))
            .values(status="processing").returning(Video.user_id, Video.url, Video.source)).first()
        if not claimed:
            return
        user_id, url, source = claimed
        log.info("video %s: started", video_id)
        existing = list(s.scalars(
            select(Tag.name).join(VideoTag, VideoTag.tag_id == Tag.id)
            .where(Tag.user_id == user_id, VideoTag.removed.is_(False))
            .group_by(Tag.id, Tag.name).order_by(func.count().desc(), Tag.name).limit(EXISTING_TAGS_MAX)))

    # Save the transcript early, so that an LLM failure does not lose it.
    def save_partial(p: PipelineResult) -> None:
        with Session.begin() as s:
            s.execute(update(Video).where(*_processing(video_id)).values(
                title=p.title, author=p.author, duration_sec=p.duration_sec, transcript=p.transcript,
                language=p.language, transcript_model=p.transcript_model))

    try:
        res = run(url, existing, on_transcript=save_partial, pace=lambda: pace_download(r), on_stage=announce,
                  summary_language=summary_language, source=source)
    except Exception as e:
        if isinstance(e, PipelineError):
            code = e.code
            log.warning("video %s failed: %s at %s", video_id, code, where(e))
        else:
            code = "timeout" if isinstance(e, JobTimeoutException) else "internal_error"
            # Log no exception text, which may hold paths and URLs.
            log.error("video %s failed: %s at %s", video_id, type(e).__name__, where(e))
        job = get_current_job()
        if isinstance(e, PipelineError) and e.transient and job and job.retries_left:
            # A row waiting for its retry must be 'pending', or requeue_stale counts it as a dead worker.
            with Session.begin() as s:
                s.execute(update(Video).where(*_processing(video_id)).values(status="pending"))
            announce("retrying")
            raise
        with Session.begin() as s:
            hit = s.execute(update(Video).where(*_processing(video_id)).values(
                status="error", error_reason=code).returning(Video.id)).first()
        return ("error", code) if hit else None

    try:
        with Session.begin() as s:
            row = s.execute(update(Video).where(*_processing(video_id)).values(
                status="done", error_reason=res.flag, title=res.title, ai_title=res.ai_title, author=res.author,
                duration_sec=res.duration_sec, transcript=res.transcript, language=res.language,
                transcript_model=res.transcript_model, ai_summary=res.summary, original_language=res.original_language,
                llm_input_tokens=res.input_tokens, llm_output_tokens=res.output_tokens).returning(Video.edited_by_user)).first()
            if row and not row.edited_by_user:
                attach_ai_tags(s, video_id, user_id, res.tags)
    # The save rolled back (deadlock, database restart), so do not leave the row in 'processing'.
    except Exception as e:
        log.error("final save of video %s failed: %s at %s", video_id, type(e).__name__, where(e))
        with Session.begin() as s:
            hit = s.execute(update(Video).where(*_processing(video_id)).values(
                status="error", error_reason="internal_error").returning(Video.id)).first()
        return ("error", "internal_error") if hit else None
    return ("done", res.flag) if row else None
