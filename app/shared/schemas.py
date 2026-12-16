from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

FINAL_STATUSES = ("done", "error")
STAGES = ("downloading", "transcribing", "summarizing", "retrying")
PROCESSING_STATUSES = ("pending", "processing")
Status = Literal["pending", "processing", "done", "error"]
NOTE_MAX = 4000
LANGUAGES = ("ru", "uk", "en")
# An unchosen setting reads as this one.
DEFAULT_LANGUAGE = "uk"
Language = Literal["ru", "uk", "en"]
ASK_MAX = 1000
# This limits manual retries counted in videos.retry_count; the worker's automatic retries must not use that column.
MAX_RETRIES = 3

# The real tag limit is MAX_TAG_LEN, checked in the route.
TagName = Annotated[str, Field(max_length=64)]


class LinkCreate(BaseModel):
    # Never accept user_id from the client. This only bounds the body; the URL length limit lives in validate_and_hash.
    url: str = Field(max_length=8192)


class DeferredCreate(BaseModel):
    # One message holds at most this many links.
    urls: list[Annotated[str, Field(min_length=1, max_length=8192)]] = Field(min_length=1, max_length=50)

    @field_validator("urls")
    @classmethod
    def _no_nul(cls, v):
        # Postgres text cannot hold NUL.
        if any("\x00" in url for url in v):
            raise ValueError("NUL")
        return v


class DeferredLinkOut(BaseModel):
    id: int
    url: str


class DeferredNext(BaseModel):
    item: DeferredLinkOut | None = None


class LinkResult(BaseModel):
    id: int
    status: str
    url: str
    duplicate: bool
    requeued: bool


class VideoMatch(BaseModel):
    field: str
    text: str | None = None


class TagCount(BaseModel):
    name: str
    count: int


class VideoOut(BaseModel):
    id: int
    url: str
    source: str = "tiktok"
    status: str
    error_reason: str | None = None
    title: str | None = None
    author: str | None = None
    duration_sec: int | None = None
    transcript: str | None = None
    ai_summary: str | None = None
    ai_title: str | None = None
    original_language: str | None = None
    ai_tags: list[str] = []
    user_tags: list[str] = []
    user_note: str | None = None
    edited_by_user: bool = False
    retry_count: int = 0
    notified_at: datetime | None = None
    created_at: datetime
    # Set only in the answer to a search.
    match: VideoMatch | None = None


class VideoList(BaseModel):
    items: list[VideoOut]
    total: int
    # A search stops counting at its cap; the bot shows the total with a "+".
    capped: bool = False
    partial: bool = False
    truncated: bool = False
    tags: list[TagCount] = []


class TagList(BaseModel):
    items: list[TagCount]
    total: int


class TagsPatch(BaseModel):
    add: list[TagName] = Field([], max_length=50)
    remove: list[TagName] = Field([], max_length=50)


class NotePatch(BaseModel):
    note: str | None = Field(None, max_length=NOTE_MAX)

    @field_validator("note")
    @classmethod
    def _no_nul(cls, v):
        # Postgres text cannot hold NUL.
        if v and "\x00" in v:
            raise ValueError("NUL")
        return v


class AskCreate(BaseModel):
    question: str = Field(max_length=ASK_MAX)

    @field_validator("question")
    @classmethod
    def _text(cls, v):
        # Postgres text cannot hold NUL.
        if not v.strip() or "\x00" in v:
            raise ValueError("empty or NUL")
        return v


class QuestionCreated(BaseModel):
    id: int


class QuestionOut(BaseModel):
    id: int
    question: str
    status: str
    error_reason: str | None = None
    found: bool | None = None
    answer: str | None = None
    video_ids: list[int] | None = None
    used: int | None = None
    total: int | None = None


class VoiceCreated(BaseModel):
    id: str


class VoiceOut(BaseModel):
    status: str
    text: str | None = None


class SettingsOut(BaseModel):
    language: str | None = None
    summary_language: str | None = None


class SettingsPatch(BaseModel):
    language: Language | None = None
    summary_language: Language | None = None

    @model_validator(mode="after")
    def _chosen(self):
        # A setting can be changed but not cleared.
        if not self.model_fields_set or any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("nothing to change")
        return self
