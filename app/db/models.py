import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    FetchedValue,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.shared.search import VECTOR_PLAIN, VECTOR_SIGNS
from app.shared.summary import LABEL_PATTERN

# Deterministic constraint names let Alembic drop or alter them later.
NAMING = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "ix": "ix_%(table_name)s_%(column_0_name)s",
}

# One weighted vector per video: A titles, B author, C summary and note, D speech; the head migration repeats it.
def _words(expr: str, weight: str) -> str:
    # The apostrophes are dropped, or the parser would split a word like "п'ять" in two.
    words = f"translate(regexp_replace({expr}, '-(?=[0-9])', ' ', 'g'), '{VECTOR_SIGNS.replace("'", "''")}', '{VECTOR_PLAIN}')"
    return f"setweight(to_tsvector('simple'::regconfig, {words}), '{weight}'::\"char\")"


SEARCH_VECTOR = " || ".join(_words(expr, weight) for expr, weight in (
    ("coalesce(title, '') || ' ' || coalesce(ai_title, '')", "A"),
    ("coalesce(author, '')", "B"),
    # The source label of a summary is left out, or a search for "speech" would find nearly every video.
    (f"regexp_replace(coalesce(ai_summary, ''), '{LABEL_PATTERN}', '') || ' ' || coalesce(user_note, '')", "C"),
    ("coalesce(transcript, '')", "D"),
))

TS = dict(type_=DateTime(timezone=True), server_default=func.now())


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    transcription_preset: Mapped[str] = mapped_column(String, server_default="economy")
    # Empty until chosen: the bot takes the language of Telegram on first contact.
    language: Mapped[str | None] = mapped_column(String)
    summary_language: Mapped[str | None] = mapped_column(String)
    last_video_number: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(**TS)


class Video(Base):
    __tablename__ = "videos"
    __table_args__ = (
        UniqueConstraint("user_id", "url_hash"),
        UniqueConstraint("user_id", "number"),
        CheckConstraint("status in ('pending','processing','done','error')", name="status"),
        CheckConstraint("char_length(url_hash) = 64", name="url_hash_len"),
        Index("ix_videos_url_hash", "url_hash"),
        Index("ix_videos_status", "status"),
        Index("ix_videos_created_at", "created_at"),
        Index("ix_videos_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # What the user and the bot call the video; a database trigger sets it, id stays internal.
    number: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    url_hash: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String, server_default="tiktok")
    source_channel: Mapped[str | None] = mapped_column(String)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String, server_default="pending")
    error_reason: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, server_default="0")
    title: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String)
    duration_sec: Mapped[int | None] = mapped_column(Integer)
    transcript: Mapped[str | None] = mapped_column(Text)
    transcript_model: Mapped[str | None] = mapped_column(String)
    language: Mapped[str | None] = mapped_column(String)
    # The language of the speech as the summary model names it; language above is Whisper's.
    original_language: Mapped[str | None] = mapped_column(String)
    transcript_confidence: Mapped[float | None] = mapped_column(Float)
    ai_summary: Mapped[str | None] = mapped_column(Text)
    # A short title from the model, shown when the original one is only hashtags or empty.
    ai_title: Mapped[str | None] = mapped_column(Text)
    user_note: Mapped[str | None] = mapped_column(Text)
    edited_by_user: Mapped[bool] = mapped_column(Boolean, server_default="false")
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Token counts cover only the summary call that produced ai_summary.
    llm_input_tokens: Mapped[int | None] = mapped_column(Integer)
    llm_output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(**TS)
    updated_at: Mapped[datetime] = mapped_column(onupdate=func.now(), **TS)
    search_vector: Mapped[str | None] = mapped_column(TSVECTOR, Computed(SEARCH_VECTOR, persisted=True), deferred=True)


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String)


class VideoTag(Base):
    __tablename__ = "video_tags"
    __table_args__ = (CheckConstraint("origin in ('ai','user')", name="origin"),)

    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True)
    origin: Mapped[str] = mapped_column(String)
    # A removed AI link stays in the table, so that a worker re-run does not add it again.
    removed: Mapped[bool] = mapped_column(Boolean, server_default="false")


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        CheckConstraint("status in ('pending','done','error')", name="status"),
        # The daily limit counts the recent questions of one user.
        Index("ix_questions_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, server_default="pending")
    error_reason: Mapped[str | None] = mapped_column(Text)
    found: Mapped[bool | None] = mapped_column(Boolean)
    answer: Mapped[str | None] = mapped_column(Text)
    # Kept as sent to the user, so deleting a video does not change an old answer.
    video_ids: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    used: Mapped[int | None] = mapped_column(Integer)
    total: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(**TS)


class DeferredLink(Base):
    """A link the rate limit refused, waiting to be posted again."""

    __tablename__ = "deferred_links"
    __table_args__ = (Index("ix_deferred_links_user_id_id", "user_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(**TS)
