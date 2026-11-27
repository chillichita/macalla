"""RQ worker tasks — video processing (step 1.4-A)."""
import logging
import threading

from redis.exceptions import LockError, RedisError
from rq import get_current_job
from rq.timeouts import JobTimeoutException
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Tag, User, Video, VideoTag
from app.db.session import get_sync_sessionmaker
from app.shared.tags import MAX_TAGS_PER_VIDEO
from app.worker.infra import get_redis, pace_download, publish_event, video_lock
from app.worker.pipeline import NO_SPEECH, PipelineError, PipelineResult, run

log = logging.getLogger(__name__)
EXISTING_TAGS_MAX = 50
LOCK_RENEW_SEC = 20  # well under the 60 s TTL of video_lock


def attach_ai_tags(session, video_id: int, user_id: int, names: list[str]) -> None:
    """Adds AI links without touching existing ones (user, or removed by the user); at most 10 active tags per video."""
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
        except RedisError as e:  # one failed renewal must not end the heartbeat
            log.warning("video lock not renewed: %s", type(e).__name__)


def process_video(video_id: int) -> None:
    """Under a per-video Redis lock: while another job holds it, this one is retried later, or exits if no retry is left."""
    with get_sync_sessionmaker().begin() as s:
        key = s.execute(select(Video.user_id, Video.url_hash, User.telegram_id)
                        .join(User, User.id == Video.user_id).where(Video.id == video_id)).first()
    if not key:  # deleted
        return
    user_id, url_hash, telegram_id = key
    r = get_redis()
    lock = video_lock(r, user_id, url_hash)
    if not lock.acquire():
        job = get_current_job()
        if job and job.retries_left:  # the holder may be a killed process: succeeding here would end the retry chain
            raise LockError("video lock is busy")
        return
    stop = threading.Event()
    heartbeat = threading.Thread(target=_keep_lock, args=(lock, stop), daemon=True)
    heartbeat.start()
    try:
        final = _process(video_id, r)
        if final:  # after commit; a lost event must not change the job result
            try:
                publish_event(r, video_id, user_id, telegram_id, *final)
            except Exception as e:
                log.warning("event for video %s not published: %s", video_id, type(e).__name__)
    finally:
        stop.set()
        heartbeat.join()  # no renewal may run after the release
        try:
            lock.release()
        except LockError:  # TTL ran out meanwhile
            pass


def _process(video_id: int, r) -> tuple[str, str | None] | None:
    """Download → transcribe → summarize → save. Failures are written as status='error' + a short code."""
    Session = get_sync_sessionmaker()
    with Session.begin() as s:
        claimed = s.execute(
            update(Video).where(Video.id == video_id, Video.status.in_(("pending", "processing")))
            .values(status="processing").returning(Video.user_id, Video.url)).first()
        if not claimed:  # deleted, or already done/error (duplicate job): nothing to do
            return
        user_id, url = claimed
        existing = list(s.scalars(
            select(Tag.name).join(VideoTag, VideoTag.tag_id == Tag.id)
            .where(Tag.user_id == user_id, VideoTag.removed.is_(False))
            .group_by(Tag.id, Tag.name).order_by(func.count().desc(), Tag.name).limit(EXISTING_TAGS_MAX)))

    def save_partial(p: PipelineResult) -> None:  # an LLM failure must not lose the transcript
        with Session.begin() as s:
            s.execute(update(Video).where(*_processing(video_id)).values(
                title=p.title, author=p.author, duration_sec=p.duration_sec, transcript=p.transcript,
                language=p.language, transcript_model=p.transcript_model))

    try:
        res = run(url, existing, on_transcript=save_partial, pace=lambda: pace_download(r))
    except Exception as e:
        if isinstance(e, PipelineError):
            code = e.code
        else:
            code = "timeout" if isinstance(e, JobTimeoutException) else "internal_error"
            log.error("video %s failed: %s", video_id, type(e).__name__)  # type only: text may hold paths and URLs
        job = get_current_job()
        if isinstance(e, PipelineError) and e.transient and job and job.retries_left:
            raise  # RQ retries with backoff; the row stays 'processing'
        with Session.begin() as s:
            hit = s.execute(update(Video).where(*_processing(video_id)).values(
                status="error", error_reason=code).returning(Video.id)).first()
        return ("error", code) if hit else None

    try:
        with Session.begin() as s:
            row = s.execute(update(Video).where(*_processing(video_id)).values(
                status="done", error_reason=NO_SPEECH if res.no_speech else None, title=res.title, author=res.author,
                duration_sec=res.duration_sec, transcript=res.transcript, language=res.language,
                transcript_model=res.transcript_model, ai_summary=res.summary,
                llm_input_tokens=res.input_tokens, llm_output_tokens=res.output_tokens).returning(Video.edited_by_user)).first()
            if row and not row[0]:  # row is None: deleted meanwhile, write nothing
                attach_ai_tags(s, video_id, user_id, res.tags)
    except Exception as e:  # rolled back (deadlock, DB restart): do not leave the row in 'processing'
        log.error("final save of video %s failed: %s", video_id, type(e).__name__)
        with Session.begin() as s:
            hit = s.execute(update(Video).where(*_processing(video_id)).values(
                status="error", error_reason="internal_error").returning(Video.id)).first()
        return ("error", "internal_error") if hit else None
    return ("done", NO_SPEECH if res.no_speech else None) if row else None
