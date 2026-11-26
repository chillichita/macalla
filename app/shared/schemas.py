from datetime import datetime

from typing import Annotated

from pydantic import BaseModel, Field, field_validator

TagName = Annotated[str, Field(max_length=64)]  # real limit (32) is checked in the route


class LinkCreate(BaseModel):
    url: str = Field(max_length=8192)  # the 2048 rule lives in validate_and_hash; this only bounds the body
    source: str = "tiktok"  # user_id is never accepted from the client


class LinkResult(BaseModel):
    id: int
    status: str
    url: str
    duplicate: bool
    requeued: bool


class VideoOut(BaseModel):
    id: int
    url: str
    status: str
    error_reason: str | None = None
    title: str | None = None
    author: str | None = None
    duration_sec: int | None = None
    transcript: str | None = None
    ai_summary: str | None = None
    ai_tags: list[str] = []
    user_tags: list[str] = []
    user_note: str | None = None
    edited_by_user: bool = False
    retry_count: int = 0  # manual retries used; the bot hides the retry button at the limit
    notified_at: datetime | None = None
    created_at: datetime


class VideoList(BaseModel):
    items: list[VideoOut]
    total: int


class TagsPatch(BaseModel):
    add: list[TagName] = Field([], max_length=50)
    remove: list[TagName] = Field([], max_length=50)


class NotePatch(BaseModel):
    note: str | None = Field(None, max_length=4000)

    @field_validator("note")
    @classmethod
    def _no_nul(cls, v):
        if v and "\x00" in v:  # Postgres text cannot hold NUL
            raise ValueError("NUL")
        return v
