import asyncio
import logging

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    current_user,
    get_queue,
    get_resolver,
    get_session,
    rate_limited_user,
)
from app.api.errors import ApiError
from app.api.search import has_tag, matched_tags, search, tag_counts, where_found
from app.api.urls import validate_and_hash
from app.db.models import Tag, User, Video, VideoTag
from app.shared.jobs import enqueue_video
from app.shared.schemas import (
    FINAL_STATUSES,
    MAX_RETRIES,
    LinkCreate,
    LinkResult,
    NotePatch,
    Status,
    TagList,
    TagsPatch,
    VideoList,
    VideoOut,
)
from app.shared.search import SEARCH_MAX
from app.shared.tags import MAX_TAG_LEN, MAX_TAGS_PER_VIDEO, normalize_tags

log = logging.getLogger("macalla.api")
router = APIRouter()

MAX_TAG_FILTERS = 10


# Call this after the commit; on failure the row goes to error, so that a repeated POST or /retry queues it again.
async def _enqueue(s: AsyncSession, queue, user: User, video_id: int, requeued: bool) -> None:
    try:
        await asyncio.to_thread(enqueue_video, queue, video_id)
    except Exception as e:
        log.warning("enqueue failed for video %s: %s", video_id, type(e).__name__)
        values = {"status": "error", "error_reason": "queue_unavailable"}
        if requeued:
            # No job was queued, so give back the retry that _requeue spent.
            values["retry_count"] = Video.retry_count - 1
        # Update pending rows only: the job may be queued despite the error, and a worker may own the row.
        await s.execute(
            update(Video).where(Video.id == video_id, Video.user_id == user.id, Video.status == "pending").values(**values))
        await s.commit()
        raise ApiError(503, "queue_unavailable")


# One atomic UPDATE moves error to pending, so that concurrent calls queue only one job.
async def _requeue(s: AsyncSession, user: User, number: int) -> int | None:
    """Return the id of the requeued video, or None."""
    return (await s.execute(
        update(Video)
        .where(Video.number == number, Video.user_id == user.id, Video.status == "error", Video.retry_count < MAX_RETRIES)
        .values(status="pending", error_reason=None, notified_at=None, retry_count=Video.retry_count + 1).returning(Video.id)
    )).scalar_one_or_none()


async def _outs(s: AsyncSession, user: User, videos: list[Video], with_transcript: bool = True) -> list[VideoOut]:
    rows = (await s.execute(
        select(VideoTag.video_id, Tag.name, VideoTag.origin)
        .join(Tag, Tag.id == VideoTag.tag_id)
        .where(VideoTag.video_id.in_([v.id for v in videos]), VideoTag.removed.is_(False), Tag.user_id == user.id)
        .order_by(Tag.name)
    )).all()
    out = []
    for v in videos:
        o = VideoOut.model_validate(v, from_attributes=True)
        o.id = v.number
        o.ai_tags = [n for i, n, org in rows if i == v.id and org == "ai"]
        o.user_tags = [n for i, n, org in rows if i == v.id and org == "user"]
        if not with_transcript:
            o.transcript = None
        out.append(o)
    return out


async def _owned(s: AsyncSession, user: User, number: int, lock: bool = False) -> Video:
    q = select(Video).where(Video.number == number, Video.user_id == user.id)
    v = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if v is None:
        raise ApiError(404, "not_found")
    return v


@router.post("/api/links", response_model=LinkResult)
async def create_link(
    body: LinkCreate,
    response: Response,
    user: User = Depends(rate_limited_user),
    s: AsyncSession = Depends(get_session),
    queue=Depends(get_queue),
    resolve=Depends(get_resolver),
):
    if body.source != "tiktok":
        raise ApiError(422, "invalid_url")
    url, h = await asyncio.to_thread(validate_and_hash, body.url, resolve)
    # The second pass covers a row deleted between the INSERT and the SELECT.
    for _ in range(2):
        new = (await s.execute(
            insert(Video).values(user_id=user.id, url_hash=h, url=url, status="pending")
            .on_conflict_do_nothing(index_elements=["user_id", "url_hash"]).returning(Video.id, Video.number)
        )).one_or_none()
        if new:
            created, (vid, number), status = True, new, "pending"
            break
        row = (await s.execute(
            select(Video.id, Video.number, Video.status, Video.url).where(Video.user_id == user.id, Video.url_hash == h)
        )).one_or_none()
        if row:
            created, (vid, number, status, url) = False, row
            break
    else:
        raise ApiError(500, "internal_error")
    requeued = not created and status == "error" and await _requeue(s, user, number) is not None
    status = "pending" if requeued else status
    await s.commit()
    if created or requeued:
        await _enqueue(s, queue, user, vid, requeued)
    response.status_code = 201 if created else 200
    return LinkResult(id=number, status=status, url=url, duplicate=not created, requeued=requeued)


async def _search_list(s: AsyncSession, user: User, q: str, where: list, limit: int, offset: int) -> VideoList:
    found = await search(s, user, q, where, limit, offset)
    items = await _outs(s, user, found.videos)
    for video, out in zip(found.videos, items):
        # The transcript is read to find the match, and a list does not send it.
        out.transcript = None
        out.match = where_found(video, out.ai_tags + out.user_tags, found.terms)
    return VideoList(items=items, total=found.total, partial=found.partial, truncated=found.truncated,
                     tags=await matched_tags(s, user, found.terms))


@router.get("/api/videos", response_model=VideoList)
async def list_videos(
    q: str | None = None,
    tag: list[str] = Query(default=[]),
    status: list[Status] = Query(default=[]),
    unnotified: bool = False,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session),
):
    # A tag that normalizes to nothing is rejected, because a dropped filter would return the whole archive.
    if (
        (q and (len(q) > SEARCH_MAX or "\x00" in q))
        or len(tag) > MAX_TAG_FILTERS
        or any(len(t) > 64 or not normalize_tags([t]) for t in tag)
    ):
        raise ApiError(422, "invalid_request")
    where = [Video.user_id == user.id]
    if status:
        where.append(Video.status.in_(status))
    if unnotified:
        where += [Video.status.in_(FINAL_STATUSES), Video.notified_at.is_(None)]
    for name in normalize_tags(tag):
        where.append(has_tag(user, Tag.name == name))
    if q:
        return await _search_list(s, user, q, where, limit, offset)
    total = (await s.execute(select(func.count()).select_from(Video).where(*where))).scalar_one()
    videos = (await s.execute(
        select(Video).where(*where).order_by(Video.created_at.desc(), Video.id.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return VideoList(items=await _outs(s, user, videos, with_transcript=False), total=total)


@router.get("/api/tags", response_model=TagList)
async def list_tags(
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session),
):
    tags = tag_counts(user)
    total = (await s.execute(select(func.count()).select_from(tags.subquery()))).scalar_one()
    rows = (await s.execute(tags.limit(limit).offset(offset))).all()
    return TagList(items=[{"name": name, "count": n} for name, n in rows], total=total)


@router.get("/api/videos/{video_id}", response_model=VideoOut)
async def get_video(video_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return (await _outs(s, user, [await _owned(s, user, video_id)]))[0]


@router.post("/api/videos/{video_id}/notified", status_code=204)
async def mark_notified(video_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    """Record that the bot sent the result card; idempotent, and unfinished videos stay untouched."""
    # Raise 404 for a foreign or missing video, because the update below would silently match nothing.
    await _owned(s, user, video_id)
    await s.execute(
        update(Video).where(Video.number == video_id, Video.user_id == user.id, Video.status.in_(FINAL_STATUSES), Video.notified_at.is_(None))
        .values(notified_at=func.now())
    )
    await s.commit()
    return Response(status_code=204)


@router.patch("/api/videos/{video_id}/tags", response_model=VideoOut)
async def update_tags(
    video_id: int, body: TagsPatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    """Apply the tag patch; removing an AI tag only marks its link as removed."""
    if not body.add and not body.remove:
        raise ApiError(422, "empty_patch")
    # The row lock serialises PATCHes of one video and waits out a concurrent DELETE.
    v = await _owned(s, user, video_id, lock=True)
    add, rem = normalize_tags(body.add), normalize_tags(body.remove)
    active = dict((await s.execute(
        select(Tag.name, VideoTag.origin).join(VideoTag, VideoTag.tag_id == Tag.id)
        .where(VideoTag.video_id == v.id, VideoTag.removed.is_(False), Tag.user_id == user.id)
    )).all())
    if (
        set(add) & set(rem)
        or any(len(t) > MAX_TAG_LEN for t in add + rem)
        or len((set(active) - set(rem)) | set(add)) > MAX_TAGS_PER_VIDEO
    ):
        raise ApiError(422, "invalid_tags")
    changed = any(active.get(t) != "user" for t in add) or any(t in active for t in rem)
    if rem:
        ids = select(Tag.id).where(Tag.user_id == user.id, Tag.name.in_(rem))
        await s.execute(delete(VideoTag).where(VideoTag.video_id == v.id, VideoTag.tag_id.in_(ids), VideoTag.origin == "user"))
        await s.execute(update(VideoTag).where(VideoTag.video_id == v.id, VideoTag.tag_id.in_(ids), VideoTag.origin == "ai").values(removed=True))
    for name in add:
        await s.execute(insert(Tag).values(user_id=user.id, name=name).on_conflict_do_nothing(index_elements=["user_id", "name"]))
        tid = (await s.execute(select(Tag.id).where(Tag.user_id == user.id, Tag.name == name))).scalar_one()
        await s.execute(
            insert(VideoTag).values(video_id=v.id, tag_id=tid, origin="user", removed=False)
            .on_conflict_do_update(index_elements=["video_id", "tag_id"], set_={"origin": "user", "removed": False})
        )
    if changed:
        v.edited_by_user = True
    await s.commit()
    return (await _outs(s, user, [v]))[0]


@router.patch("/api/videos/{video_id}/note", response_model=VideoOut)
async def update_note(
    video_id: int, body: NotePatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    if "note" not in body.model_fields_set:
        raise ApiError(422, "empty_patch")
    v = await _owned(s, user, video_id)
    note = body.note or None
    if note != v.user_note:
        v.user_note, v.edited_by_user = note, True
        await s.commit()
    return (await _outs(s, user, [v]))[0]


@router.delete("/api/videos/{video_id}", status_code=204)
async def delete_video(video_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    """Delete the video in any status together with its tag links."""
    gone = (await s.execute(delete(Video).where(Video.number == video_id, Video.user_id == user.id).returning(Video.id))).scalar_one_or_none()
    await s.commit()
    if gone is None:
        raise ApiError(404, "not_found")
    return Response(status_code=204)


@router.post("/api/videos/{video_id}/retry", response_model=VideoOut, status_code=202)
async def retry_video(
    video_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session), queue=Depends(get_queue)
):
    """Queue an error video again; respond with 404, 409 or 503 if that is not possible."""
    vid = await _requeue(s, user, video_id)
    await s.commit()
    if vid is None:
        v = await _owned(s, user, video_id)
        raise ApiError(409, "retry_limit" if v.status == "error" else "not_retryable")
    await _enqueue(s, queue, user, vid, True)
    return (await _outs(s, user, [await _owned(s, user, video_id)]))[0]
