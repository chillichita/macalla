"""POST /api/voice and GET /api/voice/{id}: refusals, the queued job, the hourly limit, isolation and expiry."""

import pytest
from api_support import TG_A, TG_B
from voice_support import AUDIO, JOB, QUEUE, Clock, error_code, unit_app

HOUR = 3600


@pytest.fixture
def app(api_nodb, monkeypatch, tmp_path):
    return unit_app(api_nodb, monkeypatch, tmp_path)


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def setting(monkeypatch, name, value):
    from app.config import settings

    monkeypatch.setattr(settings, name, value)


def statuses(app, n, tg=TG_A) -> list[int]:
    return [app.post(tg=tg).status_code for _ in range(n)]


def test_post_voice_accepted_answers_202_with_only_the_id(app):
    r = app.post()

    assert r.status_code == 202, r.text
    assert set(r.json()) == {"id"} and r.json()["id"]


def test_post_voice_twice_gives_different_ids(app):
    first, second = app.accept(), app.accept()

    assert first != second


def test_post_voice_empty_body_is_422_and_nothing_is_stored_or_queued(app):
    r = app.post(b"")

    assert r.status_code == 422 and error_code(r) == "invalid_request", r.text
    assert app.jobs == []


@pytest.mark.parametrize("size", [1, 2097152], ids=["one_byte", "exactly_the_limit"])
def test_post_voice_at_the_size_boundaries_is_accepted(app, size):
    r = app.post(b"a" * size)

    assert r.status_code == 202, r.text


def test_post_voice_one_byte_over_the_limit_is_413_and_nothing_is_stored_or_queued(app):
    r = app.post(AUDIO + b"a" * (2097153 - len(AUDIO)))

    assert r.status_code == 413 and error_code(r) == "voice_too_large", r.text
    assert app.jobs == [] and app.redis.holding(AUDIO) == []


def test_post_voice_size_limit_follows_the_setting(app, monkeypatch):
    setting(monkeypatch, "voice_max_bytes", 10)

    sizes = [app.post(b"a" * n).status_code for n in (10, 11)]

    assert sizes == [202, 413]


def test_post_voice_chunked_body_over_the_limit_is_413(app, monkeypatch):
    setting(monkeypatch, "voice_max_bytes", 100)

    async def chunks():
        for _ in range(3):
            yield b"a" * 50

    r = app.post(chunks())

    assert r.status_code == 413 and error_code(r) == "voice_too_large", r.text
    assert app.jobs == []


def test_post_voice_queues_the_recognition_job_by_name_on_the_fast_queue(app):
    voice_id = app.accept()

    (job,) = app.jobs
    assert (job.func, job.queue) == (JOB, QUEUE)
    assert app.target() == (TG_A + 1000, voice_id)
    assert app.api.queue.jobs == []


def test_post_voice_job_expires_in_the_queue_after_60_seconds_and_is_not_retried(app):
    app.accept()

    kwargs = app.jobs[0].kwargs
    assert kwargs.get("ttl") == 60 and kwargs.get("retry") is None


def test_post_voice_job_ttl_follows_the_setting(app, monkeypatch):
    setting(monkeypatch, "voice_queue_ttl", 33)

    app.accept()

    assert app.jobs[0].kwargs["ttl"] == 33


def test_post_voice_job_has_its_own_time_limit_not_the_video_one(app):
    from app.config import settings

    app.accept()

    limit = app.jobs[0].kwargs.get("job_timeout")
    assert limit is not None and settings.voice_transcribe_timeout <= limit < settings.job_timeout


def test_post_voice_job_time_limit_covers_a_longer_recognition_setting(app, monkeypatch):
    setting(monkeypatch, "voice_transcribe_timeout", 500)

    app.accept()

    assert app.jobs[0].kwargs["job_timeout"] >= 500


def test_post_voice_keeps_the_audio_in_redis_for_at_most_120_seconds(app, clock):
    app.accept()
    ttls = app.redis.holding(AUDIO)

    clock.advance(121)

    assert ttls and all(0 < t <= 120 for t in ttls)
    assert app.redis.holding(AUDIO) == []


def test_post_voice_audio_ttl_follows_the_setting(app, monkeypatch):
    setting(monkeypatch, "voice_audio_ttl", 40)

    app.accept()

    ttls = app.redis.holding(AUDIO)
    assert ttls and all(0 < t <= 40 for t in ttls)


def test_post_voice_when_redis_is_down_is_503_rate_limiter_unavailable(app):
    app.redis.down = True

    r = app.post()

    assert r.status_code == 503 and error_code(r) == "rate_limiter_unavailable", r.text
    assert app.jobs == [] and "secret-host" not in r.text


def test_post_voice_when_the_queue_is_down_is_503_queue_unavailable(app):
    app.queue_down = True

    r = app.post()

    assert r.status_code == 503 and error_code(r) == "queue_unavailable", r.text
    assert "secret-host" not in r.text


def test_post_voice_20th_of_the_hour_is_accepted_and_the_21st_refused(app):
    first = statuses(app, 20)

    r = app.post()

    assert first == [202] * 20
    assert r.status_code == 429 and error_code(r) == "voice_limit", r.text
    assert 3590 <= int(r.headers["Retry-After"]) <= HOUR
    assert len(app.jobs) == 20


def test_post_voice_hour_limit_follows_the_setting(app, monkeypatch):
    setting(monkeypatch, "voice_hour_limit", 2)

    assert statuses(app, 3) == [202, 202, 429]


def test_post_voice_limit_is_a_rolling_hour_with_the_time_until_the_oldest_leaves(app, clock):
    statuses(app, 1)
    clock.advance(1200)
    statuses(app, 19)
    clock.advance(600)

    refused = app.post()
    clock.advance(1801)
    freed = app.post()
    full_again = app.post()

    assert refused.status_code == 429, refused.text
    assert abs(int(refused.headers["Retry-After"]) - 1800) <= 5
    assert freed.status_code == 202, freed.text
    assert full_again.status_code == 429, full_again.text
    assert abs(int(full_again.headers["Retry-After"]) - 1199) <= 5


def test_post_voice_refused_over_the_limit_does_not_extend_the_window(app, monkeypatch, clock):
    setting(monkeypatch, "voice_hour_limit", 1)
    statuses(app, 1)
    clock.advance(1800)
    refused = statuses(app, 3)
    clock.advance(1801)

    r = app.post()

    assert refused == [429] * 3
    assert r.status_code == 202, r.text


@pytest.mark.parametrize("body,status", [(b"", 422), (b"a" * 101, 413)], ids=["empty", "too_large"])
def test_post_voice_refused_body_does_not_count_toward_the_limit(app, monkeypatch, body, status):
    setting(monkeypatch, "voice_hour_limit", 1)
    setting(monkeypatch, "voice_max_bytes", 100)
    refused = [app.post(body).status_code for _ in range(3)]

    r = app.post(b"ok")

    assert refused == [status] * 3
    assert r.status_code == 202, r.text


def test_post_voice_that_could_not_be_queued_does_not_count_toward_the_limit(app, monkeypatch):
    setting(monkeypatch, "voice_hour_limit", 1)
    app.queue_down = True
    statuses(app, 2)
    app.queue_down = False

    r = app.post()

    assert r.status_code == 202, r.text


def test_post_voice_that_could_not_be_recognized_still_counts(app, monkeypatch):
    setting(monkeypatch, "voice_hour_limit", 1)
    app.accept()
    app.speech.error = RuntimeError("boom")
    app.recognize_failing()

    r = app.post()

    assert r.status_code == 429 and error_code(r) == "voice_limit", r.text


def test_post_voice_limit_is_counted_per_user(app, monkeypatch):
    setting(monkeypatch, "voice_hour_limit", 1)
    statuses(app, 2, tg=TG_A)

    r = app.post(tg=TG_B)

    assert r.status_code == 202, r.text


def test_post_voice_limit_is_separate_from_the_other_limits(app, monkeypatch):
    setting(monkeypatch, "api_rate_limit", 1)
    setting(monkeypatch, "ask_rate_limit", 1)

    assert statuses(app, 3) == [202] * 3


def test_post_voice_concurrent_requests_do_not_pass_the_limit(app):
    specs = [("POST", "/api/voice", {"content": AUDIO})] * 25

    got = [r.status_code for r in app.api.gather(specs)]

    assert sorted(got) == [202] * 20 + [429] * 5
    assert len(app.jobs) == 20


def test_get_voice_before_recognition_is_pending_without_text(app):
    voice_id = app.accept()

    r = app.get(voice_id)

    assert r.status_code == 200, r.text
    assert set(r.json()) == {"status", "text"}
    assert r.json()["status"] == "pending" and not r.json()["text"]


def test_get_voice_unknown_id_is_404_not_found(app):
    r = app.get("999999999")

    assert r.status_code == 404 and error_code(r) == "not_found", r.text


@pytest.mark.parametrize("recognized", [False, True], ids=["pending", "done"])
def test_get_voice_of_another_user_is_404_not_found(app, recognized):
    voice_id = app.accept(tg=TG_A)
    if recognized:
        app.recognize()

    r = app.get(voice_id, tg=TG_B)

    assert r.status_code == 404 and error_code(r) == "not_found", r.text
    assert "свёклу" not in r.text


def test_get_voice_gives_each_user_their_own_text(app):
    first = app.accept(tg=TG_A)
    app.speech.say("фраза первого")
    app.recognize()
    second = app.accept(tg=TG_B)
    app.speech.say("фраза второго")
    app.recognize()

    texts = [app.get(first, tg=TG_A).json()["text"], app.get(second, tg=TG_B).json()["text"]]

    assert texts == ["фраза первого", "фраза второго"]


def test_get_voice_never_taken_is_404_after_ten_minutes(app, clock):
    voice_id = app.accept()
    clock.advance(601)

    r = app.get(voice_id)

    assert r.status_code == 404 and error_code(r) == "not_found", r.text


@pytest.mark.parametrize("method,path", [("POST", "/api/voice"), ("GET", "/api/voice/1")])
@pytest.mark.parametrize(
    "who,status,code",
    [({"key": None}, 401, "unauthorized"), ({"key": "wrong"}, 401, "unauthorized"),
     ({"tg": None}, 400, "bad_telegram_id"), ({"tg": 999999}, 403, "forbidden")],
    ids=["no_key", "wrong_key", "no_user", "stranger"],
)
def test_voice_endpoint_refuses_an_unauthorized_caller(api_nodb, method, path, who, status, code):
    r = api_nodb.request(method, path, content=AUDIO if method == "POST" else None, **who)

    assert r.status_code == status and error_code(r) == code, r.text
    assert api_nodb.redis.total() == 0 and api_nodb.queue.jobs == []
