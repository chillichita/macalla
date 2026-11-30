"""Questions about the archive: check the limits, queue the question for the worker and hand out the answer."""

import asyncio
import logging
import math
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import and_, exists, func, not_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ask_rate_limited_user, current_user, get_ask_queue, get_session
from app.api.errors import ApiError
from app.config import settings
from app.db.models import Question, User, Video
from app.shared.jobs import enqueue_question
from app.shared.schemas import AskCreate, QuestionCreated, QuestionOut

log = logging.getLogger("macalla.api")
router = APIRouter()
DAY = timedelta(days=1)
# On top of the queue wait and the model call, the time a worker may need to save the outcome.
ACTIVE_MARGIN = 10


async def _check_limits(s: AsyncSession, user: User) -> None:
    """Raise unless this user may ask now."""
    active = timedelta(seconds=settings.ask_queue_ttl + settings.ask_llm_timeout + ACTIVE_MARGIN)
    stale = and_(Question.status == "pending", Question.created_at <= func.now() - active)
    mine = Question.user_id == user.id
    if await s.scalar(select(exists().where(mine, Question.status == "pending", not_(stale)))):
        raise ApiError(409, "question_pending")
    # Questions that never reached the model cost nothing, so they are not counted.
    unsent = or_(stale, func.coalesce(Question.error_reason, "").in_(("queue_unavailable", "expired")))
    # The seconds until each counted question leaves the window, the oldest first.
    left = (await s.scalars(
        select(func.extract("epoch", Question.created_at + DAY - func.now()))
        .where(mine, Question.created_at > func.now() - DAY, not_(unsent)).order_by(Question.created_at))).all()
    if len(left) >= settings.ask_daily_limit:
        wait = max(math.ceil(left[len(left) - settings.ask_daily_limit]), 1)
        raise ApiError(429, "daily_limit", headers={"Retry-After": str(wait)})
    usable = or_(Video.status == "done", Video.user_note.is_not(None))
    if not await s.scalar(select(exists().where(Video.user_id == user.id, usable))):
        raise ApiError(409, "archive_empty")


@router.post("/api/ask", response_model=QuestionCreated, status_code=202)
async def create_question(
    body: AskCreate,
    user: User = Depends(ask_rate_limited_user),
    s: AsyncSession = Depends(get_session),
    queue=Depends(get_ask_queue),
):
    # The row lock makes concurrent questions of one user pass the checks one at a time.
    await s.execute(select(User.id).where(User.id == user.id).with_for_update())
    await _check_limits(s, user)
    question = Question(user_id=user.id, question=body.question)
    s.add(question)
    await s.commit()
    try:
        await asyncio.to_thread(enqueue_question, queue, question.id)
    except Exception as e:
        log.warning("enqueue failed for question %s: %s", question.id, type(e).__name__)
        await s.execute(update(Question)
                        .where(Question.id == question.id, Question.user_id == user.id, Question.status == "pending")
                        .values(status="error", error_reason="queue_unavailable"))
        await s.commit()
        raise ApiError(503, "queue_unavailable")
    return QuestionCreated(id=question.id)


@router.get("/api/questions/{question_id}", response_model=QuestionOut)
async def get_question(question_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    question = (await s.execute(
        select(Question).where(Question.id == question_id, Question.user_id == user.id))).scalar_one_or_none()
    if question is None:
        raise ApiError(404, "not_found")
    return QuestionOut.model_validate(question, from_attributes=True)
