"""Migration 0006: the search index gains the author and treats yo and the apostrophes as one sign each."""

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

TITLE = "Ёжик м’яч"
AUTHOR = "мʼята ёлкин"


def index_def(engine) -> str:
    with engine.connect() as c:
        return c.execute(
            text("select indexdef from pg_indexes where indexname = 'ix_videos_search_trgm'")
        ).scalar_one()


def search_expr() -> str:
    from app.db.models import SEARCH_EXPR

    if isinstance(SEARCH_EXPR, str):
        return SEARCH_EXPR
    return str(SEARCH_EXPR.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def insert_video(engine) -> None:
    with engine.begin() as c:
        uid = c.execute(text("insert into users(telegram_id) values (606) returning id")).scalar_one()
        c.execute(
            text("insert into videos(user_id,url_hash,url,title,author) values (:u,:h,'u',:t,:a)"),
            {"u": uid, "h": "6" * 64, "t": TITLE, "a": AUTHOR},
        )


def clear(engine) -> None:
    with engine.begin() as c:
        c.execute(text("TRUNCATE users CASCADE"))


def test_migration_0006_adds_the_author_to_the_search_index_and_downgrade_restores_the_old_one(cfg, engine):
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0005")
        old = index_def(engine)
        command.upgrade(cfg, "0006")
        new = index_def(engine)
        command.downgrade(cfg, "0005")
        restored = index_def(engine)
        command.upgrade(cfg, "0006")
        again = index_def(engine)
    finally:
        command.upgrade(cfg, "head")

    assert "author" not in old and "author" in new
    assert "using gin" in new.lower() and "gin_trgm_ops" in new
    assert restored == old and again == new


def test_migration_0006_leaves_the_stored_texts_unchanged_both_ways(cfg, engine):
    read = text("select title, author from videos")
    try:
        command.downgrade(cfg, "0005")
        insert_video(engine)
        command.upgrade(cfg, "0006")
        with engine.connect() as c:
            upgraded = tuple(c.execute(read).one())
        command.downgrade(cfg, "0005")
        with engine.connect() as c:
            downgraded = tuple(c.execute(read).one())
    finally:
        command.upgrade(cfg, "head")
        clear(engine)

    assert upgraded == (TITLE, AUTHOR) and downgraded == (TITLE, AUTHOR)


@pytest.mark.parametrize("part", ["ежик", "м'яч", "м'ята", "елкин"])
def test_search_expression_holds_title_and_author_with_one_sign_for_yo_and_apostrophes(engine, part):
    try:
        insert_video(engine)
        with engine.connect() as c:
            n = c.exec_driver_sql(
                f"select count(*) from videos where {search_expr().replace('%', '%%')} ilike %(p)s",
                {"p": f"%{part}%"},
            ).scalar_one()
    finally:
        clear(engine)

    assert n == 1
