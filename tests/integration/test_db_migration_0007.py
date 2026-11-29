"""Migration 0007: videos gain ai_title, which also joins the search index."""

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text

from integration.test_db_migration_0006 import clear, index_def, search_expr


def column(engine):
    with engine.connect() as c:
        return c.execute(text(
            "select data_type, is_nullable, column_default from information_schema.columns "
            "where table_name='videos' and column_name='ai_title'"
        )).first()


def insert(engine, **cols) -> None:
    with engine.begin() as c:
        cols["user_id"] = c.execute(text("insert into users(telegram_id) values (707) returning id")).scalar_one()
        cols.update(url_hash="7" * 64, url="u")
        names, values = ", ".join(cols), ", ".join(f":{k}" for k in cols)
        c.execute(text(f"insert into videos({names}) values ({values})"), cols)


def test_head_is_0007(cfg):
    assert ScriptDirectory.from_config(cfg).get_current_head() == "0007"


def test_migration_0007_adds_ai_title_nullable_without_default_and_downgrade_drops_it(cfg, engine):
    try:
        command.downgrade(cfg, "0006")
        before = column(engine)
        command.upgrade(cfg, "0007")
        after = column(engine)
        command.downgrade(cfg, "0006")
        restored = column(engine)
        command.upgrade(cfg, "0007")
        again = column(engine)
    finally:
        command.upgrade(cfg, "head")

    assert before is None and restored is None
    assert after is not None and after[0] in ("text", "character varying") and tuple(after[1:]) == ("YES", None)
    assert again == after


def test_migration_0007_adds_ai_title_to_the_search_index_and_downgrade_restores_the_old_one(cfg, engine):
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0006")
        old = index_def(engine)
        command.upgrade(cfg, "0007")
        new = index_def(engine)
        command.downgrade(cfg, "0006")
        restored = index_def(engine)
        command.upgrade(cfg, "0007")
        again = index_def(engine)
    finally:
        command.upgrade(cfg, "head")

    assert "ai_title" not in old and "ai_title" in new
    assert "using gin" in new.lower() and "gin_trgm_ops" in new
    assert restored == old and again == new


def test_migration_0007_keeps_existing_rows_and_leaves_their_ai_title_empty(cfg, engine):
    read = text("select title, author, ai_summary from videos")
    stored = ("Title", "alice", "Старое резюме")
    try:
        command.downgrade(cfg, "0006")
        insert(engine, title=stored[0], author=stored[1], ai_summary=stored[2])
        command.upgrade(cfg, "0007")
        with engine.connect() as c:
            upgraded = tuple(c.execute(read).one())
            ai_title = c.execute(text("select ai_title from videos")).scalar_one()
        command.downgrade(cfg, "0006")
        with engine.connect() as c:
            downgraded = tuple(c.execute(read).one())
    finally:
        command.upgrade(cfg, "head")
        clear(engine)

    assert upgraded == stored and downgraded == stored and ai_title is None


@pytest.mark.parametrize("part", ["ежик", "м'яч"])
def test_search_expression_holds_ai_title_with_one_sign_for_yo_and_apostrophes(engine, part):
    try:
        insert(engine, ai_title="Ёжик м’яч")
        with engine.connect() as c:
            n = c.exec_driver_sql(
                f"select count(*) from videos where {search_expr().replace('%', '%%')} ilike %(p)s",
                {"p": f"%{part}%"},
            ).scalar_one()
    finally:
        clear(engine)

    assert n == 1
