from alembic import command
from api_support import TG_A, TG_B, vid_url
from sqlalchemy import text
from unit import test_worker_pipeline as wp
from unit.test_worker_pipeline import user_prompt

from integration import test_worker_tasks_c as tasks_c
from integration.test_worker_ask import add_question, answer, install_llm, row
from integration.test_worker_stage_events import published, run_job

env = wp.env
rd = tasks_c.rd

INSERT = text("insert into videos(user_id, url_hash, url) values (:u, :h, 'u') "
              "on conflict (user_id, url_hash) do nothing returning number")


def _user(c, tg: int) -> int:
    return c.execute(text("insert into users(telegram_id) values (:t) returning id"), {"t": tg}).scalar_one()


def _add(c, user: int, letter: str):
    return c.execute(INSERT, {"u": user, "h": letter * 64}).scalar_one_or_none()


def test_numbers_start_at_1_per_user_and_are_never_reused(engine):
    with engine.begin() as c:
        a, b = _user(c, 1), _user(c, 2)
        assert [_add(c, a, "a"), _add(c, a, "b"), _add(c, b, "a")] == [1, 2, 1]
        # A repeated link spends no number, a deleted video frees none.
        assert _add(c, a, "a") is None
        c.execute(text("delete from videos where user_id = :u and number = 2"), {"u": a})
        assert _add(c, a, "c") == 3
        c.execute(text("TRUNCATE users CASCADE"))


def test_migration_numbers_the_existing_videos_of_each_user_by_age(engine, cfg):
    command.downgrade(cfg, "0011")
    with engine.begin() as c:
        a, b = _user(c, 1), _user(c, 2)
        for user, letter in ((a, "a"), (b, "b"), (a, "c")):
            c.execute(text("insert into videos(user_id, url_hash, url) values (:u, :h, 'u')"),
                      {"u": user, "h": letter * 64})
    command.upgrade(cfg, "head")
    with engine.begin() as c:
        got = c.execute(text("select user_id, number from videos order by id")).all()
        assert [tuple(x) for x in got] == [(a, 1), (b, 1), (a, 2)]
        assert [_add(c, a, "d"), _add(c, b, "d")] == [3, 2]
        c.execute(text("TRUNCATE users CASCADE"))


def test_api_names_a_video_by_the_users_own_number(api):
    other, mine = api.seed_video(TG_A), api.seed_video(TG_B)
    assert mine != 1

    got = api.request("GET", "/api/videos/1", tg=TG_B)
    listed = api.request("GET", "/api/videos", tg=TG_B)
    gone = api.request("DELETE", "/api/videos/1", tg=TG_B)

    assert got.json()["id"] == 1 and [v["id"] for v in listed.json()["items"]] == [1]
    assert gone.status_code == 204 and api.video_row(mine) is None and api.video_row(other) is not None


def _second_users_video(api, status="done"):
    """Return the internal id of TG_B's first video, whose number is 1 and differs from it."""
    api.seed_video(TG_A)
    vid = api.seed_video(TG_B, status=status)
    assert vid != 1
    return vid


def test_post_link_and_retry_queue_the_internal_id_and_answer_with_the_number(api):
    api.post_link(vid_url(1), tg=TG_A)
    made = api.post_link(vid_url(2), tg=TG_B)
    mine = api.sql("select max(id) from videos")[0][0]
    api.sql("update videos set status = 'error' where id = :v", v=mine)
    retried = api.request("POST", "/api/videos/1/retry", tg=TG_B)
    api.sql("update videos set status = 'error' where id = :v", v=mine)
    again = api.post_link(vid_url(2), tg=TG_B)

    assert mine != 1 and [made.json()["id"], retried.json()["id"], again.json()["id"]] == [1, 1, 1]
    assert [args[0] for _, args, _ in api.queue.jobs[1:]] == [mine, mine, mine]


def test_notified_and_note_use_the_number(api):
    mine = _second_users_video(api)

    assert api.request("POST", "/api/videos/1/notified", tg=TG_B).status_code == 204
    assert api.request("PATCH", "/api/videos/1/note", tg=TG_B, json={"note": "n"}).status_code == 200

    assert api.sql("select user_note, notified_at is not null from videos where id = :v", v=mine) == [("n", True)]


def test_the_finished_event_carries_the_number(db, rd, env, monkeypatch):
    db.video(TG_A)
    mine = db.video(TG_B)

    run_job(monkeypatch, mine)

    assert mine != 1 and {e["video_id"] for e in published(rd)} == {"1"}


def test_ask_sends_and_keeps_the_number(db, monkeypatch):
    llm = install_llm(monkeypatch)
    db.video(TG_B, "done", ai_summary="чужое")
    mine = db.video(TG_A, "done", ai_summary="борщ")
    llm.replies(answer="Смотрите #1", video_ids=[1])
    qid = add_question(db)

    answer(qid)

    assert mine != 1 and '"id": 1,' in user_prompt(llm.calls[0])
    assert (row(db, qid)["video_ids"], row(db, qid)["answer"]) == ([1], "Смотрите #1")
