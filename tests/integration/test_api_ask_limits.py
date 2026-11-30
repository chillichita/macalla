"""Limits of POST /api/ask: one question at a time, per minute, per rolling day, and concurrent requests."""

import pytest
from api_support import FULL, TG_A, TG_B

from integration.test_api_ask import QUESTION, ask, code, seed_question, use_ask_queue

HOUR = 3600
DAY = 86400


@pytest.fixture
def queue(api):
    queue = use_ask_queue(api)
    api.seed_video(TG_A)
    api.seed_video(TG_B)
    return queue


def seed_many(api, n, tg=TG_A, status="done", age=HOUR, reason=None):
    api.sql(
        "insert into questions(user_id, question, status, error_reason, created_at) "
        "select :u, 'старый вопрос', cast(:s as text), cast(:r as text), now() - :age * interval '1 second' "
        "from generate_series(1, cast(:n as int))",
        u=api.user_id(tg), s=status, r=reason, age=age, n=n,
    )


def finish(api):
    api.sql("update questions set status='done' where status='pending'")


def asked_times(api, n, tg=TG_A) -> list[int]:
    statuses = []
    for _ in range(n):
        statuses.append(ask(api, tg=tg).status_code)
        finish(api)
    return statuses


def test_ask_while_a_question_is_pending_is_refused_without_a_row_or_a_job(api, queue):
    ask(api)

    r = ask(api, "второй вопрос")

    assert r.status_code == 409 and code(r) == "question_pending", r.text
    assert api.count("questions") == 1 and len(queue.jobs) == 1


def test_ask_after_the_pending_question_is_answered_is_accepted(api, queue):
    ask(api)
    finish(api)

    r = ask(api, "второй вопрос")

    assert r.status_code == 202, r.text


def test_ask_is_not_blocked_by_another_users_pending_question(api, queue):
    ask(api, tg=TG_B)

    r = ask(api, tg=TG_A)

    assert r.status_code == 202, r.text


def test_ask_is_not_blocked_for_ever_by_a_question_that_was_never_taken(api, queue):
    seed_question(api, status="pending", age=HOUR)

    r = ask(api)

    assert r.status_code == 202, r.text


def test_ask_does_not_count_a_never_taken_question_toward_the_daily_limit(api, queue):
    seed_many(api, 49)
    seed_question(api, status="pending", age=HOUR)

    r = ask(api)

    assert r.status_code == 202, r.text


def test_ask_sixth_question_in_a_minute_is_rate_limited_with_retry_after(api, queue):
    first = asked_times(api, 5)

    r = ask(api)

    assert first == [202] * 5
    assert r.status_code == 429 and code(r) == "rate_limited", r.text
    assert 0 < int(r.headers["Retry-After"]) <= 60
    assert api.count("questions") == 5 and len(queue.jobs) == 5


def test_ask_rate_limit_follows_the_setting(api, queue, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ask_rate_limit", 2)

    statuses = asked_times(api, 3)

    assert statuses == [202, 202, 429]


def test_ask_rate_limit_is_counted_per_user(api, queue):
    asked_times(api, 6, tg=TG_A)

    r = ask(api, tg=TG_B)

    assert r.status_code == 202, r.text


def test_ask_rate_limit_is_separate_from_the_link_limit(api, queue, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "api_rate_limit", 1)
    asked_times(api, 6)

    r = api.post_link(FULL)

    assert r.status_code < 300, r.text


def test_ask_when_the_rate_limiter_is_down_answers_503_without_a_row(api, queue):
    api.redis.down = True

    r = ask(api)

    assert r.status_code == 503 and code(r) == "rate_limiter_unavailable", r.text
    assert api.count("questions") == 0 and queue.jobs == []
    assert "redis-secret-host" not in r.text


def test_ask_50th_question_of_the_day_is_accepted(api, queue):
    seed_many(api, 49)

    r = ask(api)

    assert r.status_code == 202, r.text


def test_ask_51st_question_of_the_day_is_refused_without_a_row_or_a_job(api, queue):
    seed_many(api, 50)

    r = ask(api)

    assert r.status_code == 429 and code(r) == "daily_limit", r.text
    assert api.count("questions") == 50 and queue.jobs == []


def test_ask_daily_limit_retry_after_is_the_time_until_the_oldest_question_leaves_the_window(api, queue):
    seed_many(api, 1, age=20 * HOUR)
    seed_many(api, 49, age=HOUR)

    r = ask(api)

    assert r.status_code == 429, r.text
    assert abs(int(r.headers["Retry-After"]) - 4 * HOUR) <= 120


def test_ask_daily_limit_window_is_a_rolling_24_hours(api, queue):
    seed_many(api, 50, age=DAY - 600)

    r = ask(api)

    assert r.status_code == 429 and code(r) == "daily_limit", r.text
    assert 0 < int(r.headers["Retry-After"]) <= 720


def test_ask_questions_older_than_24_hours_do_not_count(api, queue):
    seed_many(api, 49, age=HOUR)
    seed_many(api, 20, age=DAY + 600)

    r = ask(api)

    assert r.status_code == 202, r.text


@pytest.mark.parametrize("status,reason", [("done", None), ("error", "llm_error")])
def test_ask_daily_limit_counts_a_question_that_reached_the_model(api, queue, status, reason):
    seed_many(api, 49)
    seed_many(api, 1, status=status, reason=reason)

    r = ask(api)

    assert r.status_code == 429 and code(r) == "daily_limit", r.text


@pytest.mark.parametrize("reason", ["expired", "queue_unavailable"])
def test_ask_daily_limit_ignores_a_question_that_never_reached_the_model(api, queue, reason):
    seed_many(api, 49)
    seed_many(api, 10, status="error", reason=reason)

    r = ask(api)

    assert r.status_code == 202, r.text


def test_ask_daily_limit_is_counted_per_user(api, queue):
    seed_many(api, 50, tg=TG_B)

    r = ask(api, tg=TG_A)

    assert r.status_code == 202, r.text


def test_ask_daily_limit_follows_the_setting(api, queue, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ask_daily_limit", 2)
    seed_many(api, 2)

    r = ask(api)

    assert r.status_code == 429 and code(r) == "daily_limit", r.text


def at_once(api, n, tg=TG_A) -> list[int]:
    spec = ("POST", "/api/ask", {"json": {"question": QUESTION}, "tg": tg})
    return sorted(r.status_code for r in api.gather([spec] * n))


def test_ask_concurrent_requests_create_only_one_pending_question(api, queue):
    statuses = at_once(api, 5)

    assert statuses == [202, 409, 409, 409, 409]
    assert api.count("questions") == 1 and len(queue.jobs) == 1


def test_ask_concurrent_requests_do_not_pass_the_daily_limit(api, queue):
    seed_many(api, 49)

    statuses = at_once(api, 5)

    assert statuses.count(202) == 1 and set(statuses) <= {202, 409, 429}
    assert api.count("questions") == 50 and len(queue.jobs) == 1


def test_ask_concurrent_requests_do_not_pass_the_rate_limit(api, queue):
    statuses = at_once(api, 8)

    assert statuses.count(202) == 1 and set(statuses) <= {202, 409, 429}
    assert api.count("questions") == 1 and len(queue.jobs) == 1


def test_ask_concurrent_requests_of_two_users_are_both_accepted(api, queue):
    specs = [("POST", "/api/ask", {"json": {"question": QUESTION}, "tg": tg}) for tg in (TG_A, TG_B)]

    statuses = [r.status_code for r in api.gather(specs)]

    assert statuses == [202, 202]
