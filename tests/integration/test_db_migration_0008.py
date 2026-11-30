"""Migration 0008: the questions table."""

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text

from integration.test_db_migration_0006 import clear

TYPES = {
    "id": {"int4", "int8"},
    "user_id": {"int4", "int8"},
    "question": {"text", "varchar"},
    "status": {"text", "varchar"},
    "error_reason": {"text", "varchar"},
    "found": {"bool"},
    "answer": {"text", "varchar"},
    "video_ids": {"_int4"},
    "used": {"int4"},
    "total": {"int4"},
    "input_tokens": {"int4"},
    "output_tokens": {"int4"},
    "created_at": {"timestamptz"},
}


def columns(engine) -> dict[str, str]:
    with engine.connect() as c:
        rows = c.execute(text("select column_name, udt_name from information_schema.columns where table_name='questions'"))
        return dict(rows.all())


def add_user(c, tg: int) -> int:
    return c.execute(text("insert into users(telegram_id) values (:t) returning id"), {"t": tg}).scalar_one()


def add_question(c, user_id: int) -> int:
    q = "insert into questions(user_id, question, status) values (:u, 'вопрос', 'pending') returning id"
    return c.execute(text(q), {"u": user_id}).scalar_one()


def test_head_is_0008(cfg):
    assert ScriptDirectory.from_config(cfg).get_current_head() == "0008"


def test_migration_0008_creates_the_questions_table_with_the_planned_types(engine):
    found = columns(engine)

    assert set(found) == set(TYPES)
    assert {name: udt for name, udt in found.items() if udt not in TYPES[name]} == {}


def test_migration_0008_indexes_questions_by_user_and_creation_time(engine):
    with engine.connect() as c:
        indexes = c.execute(text("select indexdef from pg_indexes where tablename='questions'")).scalars().all()

    assert any("(user_id, created_at)" in x for x in indexes)


def test_migration_0008_pending_question_needs_no_result_and_gets_a_creation_time(engine):
    try:
        with engine.begin() as c:
            qid = add_question(c, add_user(c, 808))
            row = c.execute(text("select * from questions where id=:i"), {"i": qid}).mappings().one()
    finally:
        clear(engine)

    assert row["created_at"] is not None
    assert (row["answer"], row["found"], row["error_reason"]) == (None, None, None)


def test_migration_0008_deleting_a_user_deletes_only_that_users_questions(engine):
    try:
        with engine.begin() as c:
            a, b = add_user(c, 809), add_user(c, 810)
            add_question(c, a)
            kept = add_question(c, b)
            c.execute(text("delete from users where id=:u"), {"u": a})
            left = c.execute(text("select id from questions")).scalars().all()
    finally:
        clear(engine)

    assert left == [kept]


def test_migration_0008_deleting_a_video_leaves_the_question_unchanged(engine):
    read = text("select answer, video_ids from questions")
    try:
        with engine.begin() as c:
            user = add_user(c, 811)
            vid = c.execute(
                text("insert into videos(user_id,url_hash,url) values (:u,:h,'u') returning id"),
                {"u": user, "h": "8" * 64},
            ).scalar_one()
            qid = add_question(c, user)
            c.execute(
                text("update questions set status='done', answer='ответ', video_ids=array[cast(:v as int)] where id=:i"),
                {"v": vid, "i": qid},
            )
            c.execute(text("delete from videos where id=:v"), {"v": vid})
            row = tuple(c.execute(read).one())
    finally:
        clear(engine)

    assert row == ("ответ", [vid])


def test_migration_0008_downgrade_drops_the_table_and_keeps_the_videos(cfg, engine):
    try:
        command.downgrade(cfg, "0007")
        with engine.begin() as c:
            user = add_user(c, 812)
            c.execute(text("insert into videos(user_id,url_hash,url) values (:u,:h,'u')"), {"u": user, "h": "9" * 64})
        before = columns(engine)
        command.upgrade(cfg, "0008")
        created = columns(engine)
        command.downgrade(cfg, "0007")
        dropped = columns(engine)
        with engine.connect() as c:
            videos = c.execute(text("select count(*) from videos")).scalar_one()
        command.upgrade(cfg, "0008")
        again = columns(engine)
    finally:
        command.upgrade(cfg, "head")
        clear(engine)

    assert before == {} and dropped == {}
    assert created and again == created
    assert videos == 1
