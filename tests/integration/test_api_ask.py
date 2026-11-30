"""POST /api/ask and GET /api/questions/{id}: acceptance, refusals of the request, the queued job and isolation."""

import pytest
from api_support import TG_A, TG_B, FakeQueue

JOB = "app.worker.ask.answer_question"
QUESTION = "что приготовить на ужин?"
ANSWER_FIELDS = ("id", "question", "status", "error_reason", "found", "answer", "video_ids", "used", "total")


def use_ask_queue(api) -> FakeQueue:
    queue = FakeQueue()
    api.app.dependency_overrides[api.deps.get_ask_queue] = lambda: queue
    return queue


@pytest.fixture
def queue(api):
    return use_ask_queue(api)


def ask(api, question=QUESTION, tg=TG_A, **kw):
    return api.request("POST", "/api/ask", json={"question": question}, tg=tg, **kw)


def code(response) -> str:
    return response.json()["detail"]["code"]


def seed_question(api, tg=TG_A, status="done", age=0, **cols) -> int:
    cols.update(user_id=api.user_id(tg), status=status)
    cols.setdefault("question", "старый вопрос")
    names, values = ", ".join(cols), ", ".join(f":{k}" for k in cols)
    return api.sql(
        f"insert into questions({names}, created_at) values ({values}, now() - :age * interval '1 second') returning id",
        age=age, **cols,
    )[0][0]


def stored(api) -> list[tuple]:
    """Return (id, user_id, question, status, error_reason) of every question."""
    return [tuple(r) for r in api.sql("select id, user_id, question, status, error_reason from questions order by id")]


def test_ask_with_a_done_video_answers_202_with_the_question_id(api, queue):
    api.seed_video()

    r = ask(api)

    assert r.status_code == 202, r.text
    assert r.json() == {"id": stored(api)[0][0]}


def test_ask_stores_a_pending_question_of_the_caller(api, queue):
    api.seed_video()

    qid = ask(api).json()["id"]

    assert stored(api) == [(qid, api.user_id(TG_A), QUESTION, "pending", None)]


def test_ask_enqueues_the_answer_job_by_name_on_the_ask_queue(api, queue):
    api.seed_video()

    qid = ask(api).json()["id"]

    ((func, args, kwargs),) = queue.jobs
    assert func == JOB
    assert (args[0] if args else kwargs["question_id"]) == qid


def test_ask_does_not_touch_the_video_queue(api, queue):
    api.seed_video()

    r = ask(api)

    assert r.status_code == 202, r.text
    assert api.queue.jobs == []


def test_ask_job_expires_in_the_queue_after_60_seconds_and_is_not_retried(api, queue):
    api.seed_video()

    ask(api)

    ((_, _, kwargs),) = queue.jobs
    assert kwargs.get("ttl") == 60 and kwargs.get("retry") is None


def test_ask_job_ttl_follows_the_setting(api, queue, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ask_queue_ttl", 33)
    api.seed_video()

    ask(api)

    assert queue.jobs[0][2]["ttl"] == 33


@pytest.mark.parametrize(
    "body",
    [{"question": ""}, {"question": "   \n "}, {"question": "я" * 1001}, {"question": "до\u0000после"}, {},
     {"question": None}, {"question": 5}],
    ids=["empty", "blank", "1001", "nul", "missing", "null", "number"],
)
def test_ask_invalid_question_is_refused_without_a_row_or_a_job(api, queue, body):
    api.seed_video()

    r = api.request("POST", "/api/ask", json=body)

    assert r.status_code == 422 and code(r) == "invalid_request", r.text
    assert stored(api) == [] and queue.jobs == []


@pytest.mark.parametrize("question", ["я", "я" * 1000], ids=["one", "1000"])
def test_ask_question_at_the_length_boundaries_is_accepted(api, queue, question):
    api.seed_video()

    r = ask(api, question)

    assert r.status_code == 202, r.text
    assert stored(api)[0][2] == question


@pytest.mark.parametrize(
    "videos",
    [[], [{"status": "pending"}], [{"status": "processing"}], [{"status": "error", "error_reason": "llm_error"}]],
    ids=["none", "pending", "processing", "failed"],
)
def test_ask_without_done_videos_or_notes_is_refused_as_an_empty_archive(api, queue, videos):
    for video in videos:
        api.seed_video(**video)

    r = ask(api)

    assert r.status_code == 409 and code(r) == "archive_empty", r.text
    assert stored(api) == [] and queue.jobs == []


@pytest.mark.parametrize("status", ["pending", "processing", "error"])
def test_ask_with_only_a_note_on_an_unfinished_video_is_accepted(api, queue, status):
    api.seed_video(status=status, user_note="рецепт от бабушки")

    r = ask(api)

    assert r.status_code == 202, r.text


def test_ask_does_not_count_another_users_videos(api, queue):
    api.seed_video(TG_B, user_note="чужая заметка")

    r = ask(api, tg=TG_A)

    assert r.status_code == 409 and code(r) == "archive_empty", r.text
    assert stored(api) == []


def test_ask_when_the_queue_is_down_answers_503_and_keeps_the_failed_question(api, queue):
    api.seed_video()
    queue.fail = True

    r = ask(api)

    assert r.status_code == 503 and code(r) == "queue_unavailable", r.text
    assert [row[1:] for row in stored(api)] == [(api.user_id(TG_A), QUESTION, "error", "queue_unavailable")]
    assert "queue-secret-host" not in r.text


def test_ask_after_a_queue_failure_is_not_blocked_by_the_failed_question(api, queue):
    api.seed_video()
    queue.fail = True
    ask(api)
    queue.fail = False

    r = ask(api)

    assert r.status_code == 202, r.text


@pytest.mark.parametrize("kw,status", [({"key": None}, 401), ({"key": "wrong"}, 401), ({"tg": 999}, 403)])
def test_ask_without_access_is_refused_without_a_row(api, queue, kw, status):
    api.seed_video()

    r = api.request("POST", "/api/ask", json={"question": QUESTION}, **kw)

    assert r.status_code == status
    assert stored(api) == [] and queue.jobs == []


def question(api, qid, tg=TG_A, **kw):
    return api.request("GET", f"/api/questions/{qid}", tg=tg, **kw)


def test_get_question_done_returns_exactly_the_planned_fields(api):
    qid = seed_question(
        api, question=QUESTION, found=True, answer="Борщ #7", video_ids=[7, 9], used=2, total=3,
        input_tokens=100, output_tokens=20,
    )

    r = question(api, qid)

    assert r.status_code == 200, r.text
    expected = (qid, QUESTION, "done", None, True, "Борщ #7", [7, 9], 2, 3)
    assert r.json() == dict(zip(ANSWER_FIELDS, expected))


def test_get_question_pending_has_no_answer_yet(api, queue):
    api.seed_video()
    qid = ask(api).json()["id"]

    body = question(api, qid).json()

    assert (body["id"], body["question"], body["status"]) == (qid, QUESTION, "pending")
    assert body["answer"] is None and body["found"] is None and body["error_reason"] is None


@pytest.mark.parametrize("reason", ["llm_error", "expired", "queue_unavailable", "internal_error"])
def test_get_question_failed_returns_its_reason(api, reason):
    qid = seed_question(api, status="error", error_reason=reason)

    body = question(api, qid).json()

    assert (body["status"], body["error_reason"]) == ("error", reason)


def test_get_question_of_another_user_is_not_found_and_leaks_nothing(api):
    qid = seed_question(api, TG_B, question="чужой секрет", found=True, answer="тайный ответ", video_ids=[1])

    r = question(api, qid, tg=TG_A)

    assert r.status_code == 404 and code(r) == "not_found", r.text
    assert "секрет" not in r.text and "тайный" not in r.text


def test_get_question_missing_is_not_found(api):
    r = question(api, 999999)

    assert r.status_code == 404 and code(r) == "not_found", r.text


def test_get_question_without_the_api_key_is_refused(api):
    qid = seed_question(api)

    r = question(api, qid, key=None)

    assert r.status_code == 401


def test_delete_video_leaves_the_answered_question_unchanged(api):
    vid = api.seed_video()
    qid = seed_question(api, found=True, answer=f"см. #{vid}", video_ids=[vid], used=1, total=1)
    before = question(api, qid).json()

    deleted = api.request("DELETE", f"/api/videos/{vid}")

    assert deleted.status_code == 204
    assert question(api, qid).json() == before
