"""Step 1.5-B: periodic reconciliation by videos.notified_at (S1-S4). Fake API stores notified_at; fake Bot; no network."""
import asyncio

import pytest
from aiogram.exceptions import TelegramNetworkError

from bot_support import ALLOWED, STRANGER, FakeApi, FakeBot, Sleeper, api_error, make_video, run_until_cancel

OTHER = 222


@pytest.fixture(autouse=True)
def _allowed(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED, OTHER])


def sweep(bot, api):
    from app.bot.events import sweep as _sweep

    return asyncio.run(_sweep(bot, api))


# --- S1 -----------------------------------------------------------------------------------------


def test_sweep_sends_unnotified_cards_of_every_whitelisted_user_and_marks_each():
    bot, api = FakeBot(), FakeApi()
    api.add(ALLOWED, make_video(1))
    api.add(ALLOWED, make_video(2, status="error", error_reason="llm_error"))
    api.add(OTHER, make_video(3))

    n = sweep(bot, api)

    assert n == 3 and len(bot.sent) == 3
    assert sorted(m["chat_id"] for m in bot.sent) == [ALLOWED, ALLOWED, OTHER]
    assert sorted(c[2] for c in api.names("mark_notified")) == [1, 2, 3]
    assert [c[1] for c in api.names("list_unnotified")] == [ALLOWED, OTHER]


def test_sweep_does_not_query_users_outside_the_whitelist():
    bot, api = FakeBot(), FakeApi()
    api.add(STRANGER, make_video(9))

    n = sweep(bot, api)

    assert n == 0 and bot.sent == []
    assert STRANGER not in [c[1] for c in api.calls]


def test_sweep_empty_whitelist_makes_no_api_calls(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [])
    bot, api = FakeBot(), FakeApi()

    assert sweep(bot, api) == 0

    assert api.calls == []


def test_sweep_skips_already_notified_videos():
    bot, api = FakeBot(), FakeApi()
    api.add(ALLOWED, make_video(1, notified_at="2025-01-02T00:00:00Z"))

    assert sweep(bot, api) == 0

    assert bot.sent == []


# --- S2 -----------------------------------------------------------------------------------------


def test_sweep_api_error_for_one_user_does_not_stop_the_next_user():
    bot, api = FakeBot(), FakeApi()
    api.add(OTHER, make_video(3))
    api.list_errors[ALLOWED] = api_error("api_unavailable", 0)

    n = sweep(bot, api)

    assert n == 1 and [m["chat_id"] for m in bot.sent] == [OTHER]


def test_sweep_failed_send_does_not_stop_other_records_and_stays_unmarked_for_next_pass():
    bot, api = FakeBot(), FakeApi()
    api.add(ALLOWED, make_video(1))
    api.add(ALLOWED, make_video(2))
    bot.errors = [TelegramNetworkError(method=None, message="x")]  # first send fails

    first = sweep(bot, api)

    assert first == 1
    assert len(bot.sent) == 1
    assert sorted(i for i, v in api.videos.items() if v["notified_at"] is None) != []

    second = sweep(bot, api)

    assert second == 1
    assert all(v["notified_at"] is not None for v in api.videos.values())
    assert len(bot.sent) == 2


# --- S3 -----------------------------------------------------------------------------------------


def test_sweep_does_not_resend_a_card_the_stream_consumer_marked_in_the_meantime():
    bot, api = FakeBot(), FakeApi()
    api.add(ALLOWED, make_video(1))
    api.on_list = lambda: api.videos[1].update(notified_at="2025-01-02T00:00:00Z")  # marked after the snapshot was taken

    n = sweep(bot, api)

    assert n == 0 and bot.sent == []


# --- S4 -----------------------------------------------------------------------------------------


def _loop(sleeper):
    from app.bot.events import sweep_loop

    run_until_cancel(sweep_loop(FakeBot(), FakeApi(), sleep=sleeper))


def test_sweep_loop_sweeps_immediately_then_after_each_interval_sleep(monkeypatch):
    from app.bot import events

    log = []

    async def fake_sweep(bot, api, store=None):
        log.append("sweep")
        return 0

    class LoggingSleeper(Sleeper):
        async def __call__(self, seconds):
            log.append(("sleep", seconds))
            await super().__call__(seconds)

    monkeypatch.setattr(events, "sweep", fake_sweep)

    _loop(LoggingSleeper(limit=2))

    assert log == ["sweep", ("sleep", events.SWEEP_INTERVAL), "sweep", ("sleep", events.SWEEP_INTERVAL)]
    assert events.SWEEP_INTERVAL == 300


def test_sweep_loop_survives_exception_inside_sweep(monkeypatch):
    from app.bot import events

    calls = []

    async def fake_sweep(bot, api, store=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return 0

    monkeypatch.setattr(events, "sweep", fake_sweep)
    sleeper = Sleeper(limit=2)

    _loop(sleeper)

    assert len(calls) == 2 and len(sleeper.calls) == 2


def test_sweep_loop_cancelled_error_inside_sweep_ends_the_loop(monkeypatch):
    from app.bot import events

    calls = []

    async def fake_sweep(bot, api, store=None):
        calls.append(1)
        raise asyncio.CancelledError

    monkeypatch.setattr(events, "sweep", fake_sweep)
    sleeper = Sleeper(limit=5)

    _loop(sleeper)

    assert calls == [1] and sleeper.calls == []
