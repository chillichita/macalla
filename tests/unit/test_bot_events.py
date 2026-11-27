"""Step 1.5-B: app.bot.events stream consumer, deliver, main wiring, ApiClient additions (B1-B12).
Fake async Redis, fake Bot, fake ApiClient; now/sleep are injected. No Telegram, no network."""
import asyncio
from types import SimpleNamespace

import pytest
import redis.exceptions
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiohttp import web

from bot_support import (
    ALLOWED, NOW, STRANGER, FakeApi, FakeBot, FakeRedis, Sleeper, api_error, eid, fields, make_video, run_until_cancel,
)
from unit.test_bot_api_client import KEY, _error_of, _run


@pytest.fixture(autouse=True)
def _allowed(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])


def api_with(video=None, tg=ALLOWED):
    api = FakeApi()
    api.add(tg, video or make_video(1))
    return api


def handle(bot, api, f, *, entry=None, now=lambda: NOW, sleeper=None):
    from app.bot.events import handle_entry

    return asyncio.run(handle_entry(bot, api, entry or eid(), f, now=now, sleep=sleeper or Sleeper()))


def consume(bot, api, r, sleeper):
    from app.bot.events import consume as _consume

    run_until_cancel(_consume(bot, api, r, sleep=sleeper, now=lambda: NOW))


def tg_err(cls, **kw):
    return cls(method=None, message="x", **kw)


# --- B1: ensure_group ---------------------------------------------------------------------------


def test_ensure_group_creates_group_from_zero_with_mkstream():
    from app.bot.events import ensure_group
    from app.config import settings

    r = FakeRedis()

    asyncio.run(ensure_group(r))

    assert r.group_calls == [(settings.events_stream, "bot", "0", True)]


def test_ensure_group_busygroup_is_ignored():
    from app.bot.events import ensure_group

    r = FakeRedis()
    r.group_error = redis.exceptions.ResponseError("BUSYGROUP Consumer Group name already exists")

    asyncio.run(ensure_group(r))  # must not raise


def test_ensure_group_other_response_error_propagates():
    from app.bot.events import ensure_group

    r = FakeRedis()
    r.group_error = redis.exceptions.ResponseError("ERR something else")

    with pytest.raises(redis.exceptions.ResponseError):
        asyncio.run(ensure_group(r))


# --- B2: happy path -----------------------------------------------------------------------------


def test_handle_entry_done_event_sends_one_card_then_marks_notified_and_returns_true():
    bot, api = FakeBot(), api_with()

    assert handle(bot, api, fields(video_id=1)) is True

    assert api.names("get_video") == [("get_video", ALLOWED, 1)]
    assert len(bot.sent) == 1
    assert bot.sent[0]["chat_id"] == ALLOWED and bot.sent[0]["parse_mode"] == "HTML" and bot.sent[0]["text"]
    assert api.names("mark_notified") == [("mark_notified", ALLOWED, 1)]
    assert [c[0] for c in api.calls] == ["get_video", "mark_notified"]


def test_consume_acks_exactly_once_and_after_send_message():
    order = []
    bot, api, r = FakeBot(order), api_with(), FakeRedis(order, max_reads=4)
    r.add(eid(0), fields(video_id=1))

    consume(bot, api, r, Sleeper())

    assert r.acked == [eid(0)]
    assert order == ["send", "ack"]


# --- B3: read order -----------------------------------------------------------------------------


def test_consume_reads_history_before_new_and_rereads_unacked_without_blocking_new_entries():
    bot, api, r = FakeBot(), FakeApi(), FakeRedis()
    api.add(ALLOWED, make_video(1))
    api.add(ALLOWED, make_video(2))
    api.get_errors[1] = api_error("api_unavailable", 0)  # old entry stays unacked
    r.add(eid(0), fields(video_id=1))
    r.add(eid(1), fields(video_id=2))

    consume(bot, api, r, Sleeper(limit=2))

    assert r.read_ids[:3] == ["0", ">", "0"]
    assert r.acked == [eid(1)]  # the stuck entry did not hold back the new one
    assert len(api.names("get_video")) >= 3
    assert [c for c in api.names("get_video") if c[2] == 2] == [("get_video", ALLOWED, 2)]


# --- B4: permanent reasons -> ack without sending ------------------------------------------------


@pytest.mark.parametrize(
    "over",
    [
        {"schema_version": "2"},
        {"schema_version": None},
        {"video_id": None},
        {"video_id": "abc"},
        {"telegram_id": None},
        {"telegram_id": "abc"},
        {"event": "something_else"},
    ],
    ids=["schema2", "no_schema", "no_video", "bad_video", "no_tg", "bad_tg", "other_event"],
)
def test_handle_entry_malformed_or_foreign_event_is_acked_without_sending(over):
    bot, api = FakeBot(), api_with()

    assert handle(bot, api, fields(**over)) is True

    assert bot.sent == [] and api.names("mark_notified") == []


def test_handle_entry_telegram_id_outside_whitelist_acks_and_touches_nothing():
    bot, api = FakeBot(), api_with(tg=STRANGER)

    assert handle(bot, api, fields(telegram_id=STRANGER)) is True

    assert api.calls == [] and bot.sent == []


@pytest.mark.parametrize(
    "err",
    [api_error("not_found", 404), api_error("unauthorized", 401), api_error("forbidden", 403), api_error("zzz", 418)],
    ids=["404", "401", "403", "unknown"],
)
def test_handle_entry_permanent_api_error_acks_without_sending(err):
    bot, api = FakeBot(), api_with()
    api.get_errors[1] = err

    assert handle(bot, api, fields()) is True

    assert bot.sent == []


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_handle_entry_non_final_status_acks_without_sending(status):
    bot, api = FakeBot(), api_with(make_video(1, status=status))

    assert handle(bot, api, fields()) is True

    assert bot.sent == [] and api.names("mark_notified") == []


@pytest.mark.parametrize("cls", [TelegramForbiddenError, TelegramBadRequest])
def test_handle_entry_permanent_telegram_refusal_acks_after_attempt(cls):
    bot, api = FakeBot(), api_with()
    bot.errors = [tg_err(cls)]

    assert handle(bot, api, fields()) is True

    assert api.names("get_video") and bot.errors == []  # send_message was called and raised


# --- B5: temporary reasons -> no ack ------------------------------------------------------------


@pytest.mark.parametrize(
    "err",
    [api_error("api_unavailable", 0), api_error("unknown", 500), api_error("unknown", 502), api_error("rate_limited", 429, retry_after=3)],
    ids=["unavailable", "500", "502", "429"],
)
def test_handle_entry_temporary_api_error_is_not_acked(err):
    bot, api = FakeBot(), api_with()
    api.get_errors[1] = err

    assert handle(bot, api, fields()) is False

    assert bot.sent == []


def test_handle_entry_telegram_network_error_is_not_acked_and_not_marked():
    bot, api = FakeBot(), api_with()
    bot.errors = [tg_err(TelegramNetworkError)]

    assert handle(bot, api, fields()) is False

    assert api.names("mark_notified") == []


def test_handle_entry_telegram_retry_after_sleeps_that_long_and_is_not_acked():
    bot, api, sleeper = FakeBot(), api_with(), Sleeper()
    bot.errors = [tg_err(TelegramRetryAfter, retry_after=7)]

    assert handle(bot, api, fields(), sleeper=sleeper) is False

    assert sleeper.calls == [7]
    assert api.names("mark_notified") == []


# --- B6: age ------------------------------------------------------------------------------------


def test_handle_entry_temporary_failure_younger_than_24h_is_not_acked():
    bot, api = FakeBot(), api_with()
    api.get_errors[1] = api_error("api_unavailable", 0)

    assert handle(bot, api, fields(), now=lambda: NOW + 86400 - 10) is False


def test_handle_entry_temporary_failure_older_than_24h_is_acked_and_skipped():
    bot, api = FakeBot(), api_with()
    api.get_errors[1] = api_error("api_unavailable", 0)

    assert handle(bot, api, fields(), now=lambda: NOW + 86400 + 10) is True

    assert bot.sent == []


# --- B7: dedup ----------------------------------------------------------------------------------


def test_handle_entry_already_notified_video_sends_nothing_and_acks():
    bot, api = FakeBot(), api_with(make_video(1, notified_at="2025-01-02T00:00:00Z"))

    assert handle(bot, api, fields()) is True

    assert bot.sent == [] and api.names("mark_notified") == []


def test_handle_entry_mark_notified_failure_after_send_still_acks_and_does_not_raise():
    bot, api = FakeBot(), api_with()
    api.mark_error = api_error("api_unavailable", 0)

    assert handle(bot, api, fields()) is True

    assert len(bot.sent) == 1


def test_deliver_concurrent_calls_for_one_video_send_exactly_one_card():
    from app.bot.events import deliver

    bot, api = FakeBot(yield_on_send=True), api_with()

    async def both():
        return await asyncio.gather(deliver(bot, api, ALLOWED, 1), deliver(bot, api, ALLOWED, 1))

    results = asyncio.run(both())

    assert len(bot.sent) == 1
    assert sorted(results) == ["sent", "skipped"]


# --- B7a: deliver -------------------------------------------------------------------------------


def test_deliver_forbidden_is_skipped_and_marked_notified():
    from app.bot.events import deliver

    bot, api = FakeBot(), api_with()
    bot.errors = [tg_err(TelegramForbiddenError)]

    assert asyncio.run(deliver(bot, api, ALLOWED, 1)) == "skipped"

    assert api.names("mark_notified") == [("mark_notified", ALLOWED, 1)]


def test_deliver_bad_request_retries_once_as_plain_text_and_still_sends_the_card():
    from app.bot.events import deliver

    bot, api = FakeBot(), api_with(make_video(1, title="T"))
    bot.errors = [tg_err(TelegramBadRequest)]  # the HTML send is rejected, the plain one goes through

    assert asyncio.run(deliver(bot, api, ALLOWED, 1)) == "sent"

    assert len(bot.sent) == 1 and bot.sent[0]["parse_mode"] is None and "<b>#1</b>" not in bot.sent[0]["text"]
    assert api.names("mark_notified") == [("mark_notified", ALLOWED, 1)]


def test_deliver_plain_text_retry_switches_the_default_html_parse_mode_off():
    from app.bot.events import deliver

    link = '<a href="https://evil.example">click</a>'
    bot, api = FakeBot(), api_with(make_video(1, title=link))
    bot.errors = [tg_err(TelegramBadRequest)]

    asyncio.run(deliver(bot, api, ALLOWED, 1))

    # the bot's default parse_mode is HTML, so omitting the argument is not enough: it must be an explicit None
    assert "parse_mode" in bot.sent[0] and bot.sent[0]["parse_mode"] is None
    assert link in bot.sent[0]["text"]


def test_deliver_bad_request_on_both_tries_is_skipped_and_marked_notified():
    from app.bot.events import deliver

    bot, api = FakeBot(), api_with()
    bot.errors = [tg_err(TelegramBadRequest), tg_err(TelegramBadRequest)]

    assert asyncio.run(deliver(bot, api, ALLOWED, 1)) == "skipped"

    assert api.names("mark_notified") == [("mark_notified", ALLOWED, 1)]


def test_deliver_bad_request_then_network_error_is_not_marked():
    from app.bot.events import deliver

    bot, api = FakeBot(), api_with()
    bot.errors = [tg_err(TelegramBadRequest), tg_err(TelegramNetworkError)]

    with pytest.raises(TelegramNetworkError):
        asyncio.run(deliver(bot, api, ALLOWED, 1))

    assert api.names("mark_notified") == []


def test_deliver_transient_telegram_error_propagates_without_marking():
    from app.bot.events import deliver

    bot, api = FakeBot(), api_with()
    bot.errors = [tg_err(TelegramNetworkError)]

    with pytest.raises(TelegramNetworkError):
        asyncio.run(deliver(bot, api, ALLOWED, 1))

    assert api.names("mark_notified") == []


def test_deliver_transient_api_error_propagates_without_marking():
    from app.bot.api_client import BotApiError
    from app.bot.events import deliver

    bot, api = FakeBot(), api_with()
    api.get_errors[1] = api_error("api_unavailable", 0)

    with pytest.raises(BotApiError):
        asyncio.run(deliver(bot, api, ALLOWED, 1))

    assert api.names("mark_notified") == [] and bot.sent == []


def test_deliver_success_returns_sent():
    from app.bot.events import deliver

    assert asyncio.run(deliver(FakeBot(), api_with(), ALLOWED, 1)) == "sent"


# --- B8: consume resilience ---------------------------------------------------------------------


def test_consume_connection_error_pauses_5s_and_keeps_going():
    bot, api, r, sleeper = FakeBot(), api_with(), FakeRedis(max_reads=6), Sleeper()
    r.errors = [redis.exceptions.ConnectionError("down")]
    r.add(eid(0), fields(video_id=1))

    consume(bot, api, r, sleeper)

    assert sleeper.calls[0] == 5
    assert r.acked == [eid(0)]


def test_consume_nogroup_error_recreates_group():
    bot, api, r = FakeBot(), api_with(), FakeRedis(max_reads=6)
    r.errors = [redis.exceptions.ResponseError("NOGROUP No such key 'macalla:events' or consumer group 'bot'")]
    r.add(eid(0), fields(video_id=1))

    consume(bot, api, r, Sleeper())

    assert len(r.group_calls) >= 2
    assert r.acked == [eid(0)]


def test_consume_cancelled_error_ends_the_loop():
    bot, api, r = FakeBot(), api_with(), FakeRedis()
    r.errors = [asyncio.CancelledError()]

    consume(bot, api, r, Sleeper())

    assert len(r.read_ids) == 1


def test_consume_pause_between_failing_passes_doubles_up_to_60():
    bot, api, r, sleeper = FakeBot(), api_with(), FakeRedis(), Sleeper(limit=8)
    api.get_errors[1] = api_error("api_unavailable", 0)
    r.add(eid(0), fields(video_id=1))

    consume(bot, api, r, sleeper)

    assert sleeper.calls == [1, 2, 4, 8, 16, 32, 60, 60]


def test_consume_pause_resets_after_a_clean_pass():
    bot, api, r, sleeper = FakeBot(), FakeApi(), FakeRedis(), Sleeper(limit=4)
    api.add(ALLOWED, make_video(1))
    api.add(ALLOWED, make_video(2))
    api.get_errors[1] = api_error("api_unavailable", 0)
    api.get_errors[2] = api_error("api_unavailable", 0)
    r.add(eid(0), fields(video_id=1))
    sleeper.hooks[3] = lambda: api.get_errors.pop(1)  # event 1 heals after the third pause

    def inject(fake, rid):
        if rid == "0" and eid(0) in fake.acked and len(fake.stream) == 1:
            fake.add(eid(1), fields(video_id=2))  # new failing event after a clean pass

    r.on_read = inject

    consume(bot, api, r, sleeper)

    assert sleeper.calls == [1, 2, 4, 1]


# --- B9 / B10 are in test_bot_card.py (card) and here (whitelist) -------------------------------


def test_consume_event_for_stranger_makes_no_api_calls_and_is_acked():
    bot, api, r = FakeBot(), api_with(tg=STRANGER), FakeRedis(max_reads=4)
    r.add(eid(0), fields(video_id=1, telegram_id=STRANGER))

    consume(bot, api, r, Sleeper())

    assert api.calls == [] and bot.sent == []
    assert r.acked == [eid(0)]


# --- B11: main ----------------------------------------------------------------------------------


def test_main_runs_consumer_and_sweep_as_tasks_and_cancels_them_and_closes_everything(monkeypatch):
    import redis.asyncio

    from app.bot import events
    from app.bot import main as bot_main
    from app.config import settings

    state = {"started": [], "cancelled": [], "api_closed": False, "session_closed": False}
    fake_r = FakeRedis()

    def forever(name):
        async def run(*a, **k):
            state["started"].append(name)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                state["cancelled"].append(name)
                raise

        return run

    class FakeBotCls:
        def __init__(self, *a, **k):
            async def close():
                state["session_closed"] = True

            self.session = SimpleNamespace(close=close)

    class FakeApiCls:
        def __init__(self, *a, **k):
            pass

        async def close(self):
            state["api_closed"] = True

    async def _close_storage():
        pass

    class FakeDp:
        update = SimpleNamespace(outer_middleware=lambda m: None)
        storage = SimpleNamespace(close=_close_storage)

        def __init__(self, *a, **k):
            pass

        def include_router(self, *a):
            pass

        def __setitem__(self, k, v):
            pass

        async def start_polling(self, *a, **k):
            for _ in range(10):
                await asyncio.sleep(0)  # let the background tasks start

    def _from_url(cls, *a, **k):
        state["redis_kwargs"] = k
        return fake_r

    from_url = classmethod(_from_url)
    monkeypatch.setattr(settings, "telegram_bot_token", "123:token")
    monkeypatch.setattr(redis.asyncio.Redis, "from_url", from_url)
    monkeypatch.setattr(redis.asyncio, "from_url", lambda *a, **k: fake_r, raising=False)
    for mod in (events, bot_main):
        monkeypatch.setattr(mod, "consume", forever("consume"), raising=False)
        monkeypatch.setattr(mod, "sweep_loop", forever("sweep"), raising=False)
    monkeypatch.setattr(bot_main, "Bot", FakeBotCls)
    monkeypatch.setattr(bot_main, "ApiClient", FakeApiCls)
    monkeypatch.setattr(bot_main, "Dispatcher", FakeDp)

    asyncio.run(bot_main.main())

    assert sorted(state["started"]) == ["consume", "sweep"]
    assert sorted(state["cancelled"]) == ["consume", "sweep"]
    assert fake_r.closed is True
    assert state["api_closed"] is True and state["session_closed"] is True
    # redis-py 8 defaults to socket_timeout=5, equal to XREADGROUP BLOCK 5000: every idle read would time out
    assert state["redis_kwargs"]["socket_timeout"] > 5


# --- B12: ApiClient additions -------------------------------------------------------------------


def test_get_video_gets_video_path_with_both_headers():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, key=request.headers.get("X-Api-Key"), tg=request.headers.get("X-Telegram-Id"))
        return web.json_response({"id": 5, "status": "done"})

    res = _run(handler, lambda c: c.get_video(321, 5))

    assert seen == {"method": "GET", "path": "/api/videos/5", "key": KEY, "tg": "321"}
    assert res == {"id": 5, "status": "done"}


def test_list_unnotified_sends_flag_and_default_limit_100():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, query=dict(request.query), key=request.headers.get("X-Api-Key"), tg=request.headers.get("X-Telegram-Id"))
        return web.json_response({"items": [], "total": 0})

    res = _run(handler, lambda c: c.list_unnotified(321))

    assert seen == {"method": "GET", "path": "/api/videos", "query": {"unnotified": "true", "limit": "100"}, "key": KEY, "tg": "321"}
    assert res == {"items": [], "total": 0}


def test_list_unnotified_passes_custom_limit():
    seen = {}

    async def handler(request):
        seen.update(query=dict(request.query))
        return web.json_response({"items": [], "total": 0})

    _run(handler, lambda c: c.list_unnotified(1, limit=7))

    assert seen["query"] == {"unnotified": "true", "limit": "7"}


def test_mark_notified_posts_and_returns_none_on_204():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, key=request.headers.get("X-Api-Key"), tg=request.headers.get("X-Telegram-Id"))
        return web.Response(status=204)

    res = _run(handler, lambda c: c.mark_notified(321, 5))

    assert res is None
    assert seen == {"method": "POST", "path": "/api/videos/5/notified", "key": KEY, "tg": "321"}


@pytest.mark.parametrize("call", ["get_video", "mark_notified"])
def test_get_video_and_mark_notified_404_raise_not_found(call):
    async def handler(request):
        return web.json_response({"detail": {"code": "not_found", "message": "m"}}, status=404)

    err = _error_of(handler, lambda c: getattr(c, call)(1, 5))

    assert (err.status, err.code) == (404, "not_found")
