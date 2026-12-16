from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, UniqueConstraint

from app.db.models import Base

T = Base.metadata.tables


def unique_sets(table):
    return {tuple(c.name for c in u.columns) for u in table.constraints if isinstance(u, UniqueConstraint)}


def test_tables_and_columns():
    assert {"users", "videos", "tags", "video_tags"} <= set(T)
    assert {
        "id", "user_id", "number", "url_hash", "url", "source", "source_channel", "import_batch_id", "status",
        "error_reason", "retry_count", "title", "author", "duration_sec", "transcript", "transcript_model",
        "language", "original_language", "transcript_confidence", "ai_summary", "ai_title", "user_note", "edited_by_user", "created_at", "updated_at",
        "notified_at",
        "llm_input_tokens", "llm_output_tokens", "search_vector",
    } == set(T["videos"].c.keys())
    assert {"id", "telegram_id", "transcription_preset", "language", "summary_language", "last_video_number", "created_at"} == set(T["users"].c.keys())
    assert {"id", "user_id", "name"} == set(T["tags"].c.keys())
    assert {"video_id", "tag_id", "origin", "removed"} == set(T["video_tags"].c.keys())


def test_videos_notified_at_is_nullable_timestamptz_without_default():
    col = T["videos"].c.notified_at
    assert isinstance(col.type, DateTime) and col.type.timezone
    assert col.nullable is True
    assert col.server_default is None and col.default is None


def test_video_tags_removed_is_not_null_boolean_default_false():
    col = T["video_tags"].c.removed
    assert isinstance(col.type, Boolean) and col.nullable is False
    assert col.server_default is not None and "false" in str(col.server_default.arg).lower()


def test_unique_constraints_per_user():
    assert ("user_id", "url_hash") in unique_sets(T["videos"])
    assert ("user_id", "name") in unique_sets(T["tags"])
    assert T["users"].c.telegram_id.unique


def test_check_constraints():
    sql = lambda t: " ".join(str(c.sqltext) for c in T[t].constraints if isinstance(c, CheckConstraint))
    for s in ("pending", "processing", "done", "error", "char_length"):
        assert s in sql("videos")
    assert "ai" in sql("video_tags") and "user" in sql("video_tags")


def test_types_and_defaults():
    assert isinstance(T["users"].c.telegram_id.type, BigInteger)
    assert T["users"].c.language.nullable and T["users"].c.language.server_default is None
    for t in T.values():
        for col in t.c:
            if isinstance(col.type, DateTime):
                assert col.type.timezone, f"{t.name}.{col.name} must be timestamptz"


def test_foreign_keys_cascade():
    fks = [fk for t in T.values() for fk in t.foreign_keys]
    # The six are the user_id of videos, tags, questions and deferred_links, and both video_tags columns.
    assert len(fks) == 6
    assert all(fk.ondelete == "CASCADE" for fk in fks)


def test_naming_convention_and_indexes():
    assert {"pk", "fk", "uq", "ck", "ix"} <= set(Base.metadata.naming_convention)
    idx = {tuple(c.name for c in i.columns) for i in T["videos"].indexes if i.columns}
    assert {("url_hash",), ("status",), ("created_at",)} <= idx
    assert any(i.dialect_options["postgresql"]["using"] == "gin" for i in T["videos"].indexes)
    assert any(i.columns.keys() == ["tag_id"] for i in T["video_tags"].indexes)


def test_session_import_does_not_connect():
    import app.db.session as s

    assert callable(s.get_sync_sessionmaker) and callable(s.get_async_sessionmaker)
    assert s.get_sync_sessionmaker() is s.get_sync_sessionmaker()
