"""Migration 0009: the language settings, the original language of a video and the search index."""

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text

from integration.test_db_migration_0006 import clear, index_def, search_expr

NEW_COLUMNS = [("users", "summary_language"), ("videos", "original_language")]
UK_LABELS = ["За мовленням: ", "За описом: ", "За мовленням і описом: "]


def column(engine, table, name):
    """Return (type, is nullable, default) of a column, or None."""
    q = text("select udt_name, is_nullable, column_default from information_schema.columns "
             "where table_name=:t and column_name=:c")
    with engine.connect() as c:
        row = c.execute(q, {"t": table, "c": name}).first()
        return tuple(row) if row else None


def add_user(c, tg: int, **cols) -> int:
    cols["telegram_id"] = tg
    names, values = ", ".join(cols), ", ".join(f":{k}" for k in cols)
    return c.execute(text(f"insert into users({names}) values ({values}) returning id"), cols).scalar_one()


def add_video(c, user_id: int, **cols) -> None:
    cols.update(user_id=user_id, url_hash="9" * 64, url="u")
    names, values = ", ".join(cols), ", ".join(f":{k}" for k in cols)
    c.execute(text(f"insert into videos({names}) values ({values})"), cols)


def test_head_is_0009(cfg):
    assert ScriptDirectory.from_config(cfg).get_current_head() == "0009"


@pytest.mark.parametrize("table,name", [("users", "language"), *NEW_COLUMNS])
def test_migration_0009_language_column_is_nullable_text_without_default(engine, table, name):
    found = column(engine, table, name)

    assert found and found[0] in ("text", "varchar", "bpchar") and found[1:] == ("YES", None)


def test_migration_0009_new_user_and_video_have_no_language(engine):
    try:
        with engine.begin() as c:
            add_video(c, add_user(c, 901))
            user = tuple(c.execute(text("select language, summary_language from users")).one())
            original = c.execute(text("select original_language from videos")).scalar_one()
    finally:
        clear(engine)

    assert user == (None, None) and original is None


def test_migration_0009_resets_the_language_of_existing_users_and_keeps_their_data(cfg, engine):
    try:
        command.downgrade(cfg, "0008")
        with engine.begin() as c:
            first = add_user(c, 902)
            add_user(c, 903, language="ru", transcription_preset="quality")
            add_video(c, first, language="en", ai_summary="По речи: суп.", title="t")
        command.upgrade(cfg, "0009")
        with engine.connect() as c:
            users = c.execute(text(
                "select telegram_id, language, summary_language, transcription_preset from users order by telegram_id"
            )).all()
            video = tuple(c.execute(text(
                "select user_id, language, original_language, ai_summary, title from videos")).one())
    finally:
        command.upgrade(cfg, "head")
        clear(engine)

    assert [tuple(u) for u in users] == [(902, None, None, "economy"), (903, None, None, "quality")]
    assert video == (first, "en", None, "По речи: суп.", "t")


def test_migration_0009_downgrade_restores_the_old_columns_with_users_who_chose_nothing(cfg, engine):
    try:
        command.downgrade(cfg, "0008")
        before = column(engine, "users", "language")
        command.upgrade(cfg, "0009")
        with engine.begin() as c:
            add_video(c, add_user(c, 904))
        command.downgrade(cfg, "0008")
        restored = column(engine, "users", "language")
        dropped = [column(engine, t, n) for t, n in NEW_COLUMNS]
        with engine.connect() as c:
            kept = c.execute(text("select count(*) from users u join videos v on v.user_id=u.id")).scalar_one()
        command.upgrade(cfg, "0009")
        again = [column(engine, t, n) for t, n in NEW_COLUMNS]
    finally:
        command.upgrade(cfg, "head")
        clear(engine)

    assert restored == before and before[1] == "NO"
    assert dropped == [None, None] and all(again)
    assert kept == 1


def test_migration_0009_changes_the_search_index_and_downgrade_restores_the_old_one(cfg, engine):
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0008")
        old = index_def(engine)
        command.upgrade(cfg, "0009")
        new = index_def(engine)
        command.downgrade(cfg, "0008")
        restored = index_def(engine)
        command.upgrade(cfg, "0009")
        again = index_def(engine)
    finally:
        command.upgrade(cfg, "head")

    assert "За мовленням" not in old and new != old
    assert "using gin" in new.lower() and "gin_trgm_ops" in new
    assert restored == old and again == new


def test_search_expression_of_the_models_is_the_one_of_the_head_index(engine):
    head = index_def(engine)
    with engine.connect() as c:
        c.execute(text(f"create index ix_model_expr on videos using gin ({search_expr()} gin_trgm_ops)"))
        model = c.execute(text("select indexdef from pg_indexes where indexname='ix_model_expr'")).scalar_one()
        c.rollback()

    assert "мовлен" in head
    assert model.replace("ix_model_expr", "ix_videos_search_trgm") == head


@pytest.mark.parametrize("label", UK_LABELS)
def test_search_expression_skips_a_ukrainian_source_label_and_keeps_the_text(engine, label):
    try:
        with engine.begin() as c:
            add_video(c, add_user(c, 905), ai_summary=label + "як зварити борщ.")
        with engine.connect() as c:
            found = [
                c.exec_driver_sql(
                    f"select count(*) from videos where {search_expr().replace('%', '%%')} ilike %(p)s",
                    {"p": f"%{part}%"},
                ).scalar_one()
                for part in (label.rstrip(": "), "борщ")
            ]
    finally:
        clear(engine)

    assert found == [0, 1]
