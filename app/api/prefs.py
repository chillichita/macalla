"""The settings of a user: the language of the bot and the language of new summaries."""

from fastapi import APIRouter, Depends
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, get_session
from app.db.models import User
from app.shared.schemas import SettingsOut, SettingsPatch

router = APIRouter()


@router.get("/api/settings", response_model=SettingsOut)
async def get_settings(user: User = Depends(current_user)):
    return SettingsOut.model_validate(user, from_attributes=True)


@router.patch("/api/settings", response_model=SettingsOut)
async def update_settings(body: SettingsPatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    row = (await s.execute(
        update(User).where(User.id == user.id).values(**body.model_dump(exclude_unset=True))
        .returning(User.language, User.summary_language))).one()
    await s.commit()
    return SettingsOut.model_validate(row, from_attributes=True)
