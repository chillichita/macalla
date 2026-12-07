"""The links a rate limit refused: the bot stores them here and posts them again later."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, get_session
from app.db.models import DeferredLink, User
from app.shared.schemas import DeferredCreate, DeferredLinkOut, DeferredNext

router = APIRouter()


@router.post("/api/deferred", status_code=204)
async def add_links(body: DeferredCreate, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    s.add_all([DeferredLink(user_id=user.id, url=url) for url in body.urls])
    await s.commit()
    return Response(status_code=204)


@router.get("/api/deferred", response_model=DeferredNext)
async def next_link(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    row = (await s.execute(
        select(DeferredLink).where(DeferredLink.user_id == user.id).order_by(DeferredLink.id).limit(1))).scalar_one_or_none()
    return DeferredNext(item=row and DeferredLinkOut(id=row.id, url=row.url))


@router.delete("/api/deferred/{link_id}", status_code=204)
async def drop_link(link_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.execute(delete(DeferredLink).where(DeferredLink.id == link_id, DeferredLink.user_id == user.id))
    await s.commit()
    return Response(status_code=204)
