"""Voice messages: inputs that change while the phrase is being recognized, expiry, failures and restarts."""

import logging
import time

import aiohttp
import pytest
from aiogram.types import Chat, Message, Update, User
from bot_support import ALLOWED, api_error

from unit.test_bot_ask_base import DATE
from unit.test_bot_ux_a_base import video
from unit.test_bot_voice_base import (
    CHOICE_ROWS,
    FAILED,
    FIND,
    SAVE,
    STALE,
    WORKING,
    done,
    queries,
    recognized,
    send_voice,
    speak,
    voice_harness,
)

NOTE_TIMEOUT = "❗ Заметка не сохранена: время ожидания вышло."


@pytest.fixture
def h(monkeypatch):
    with voice_harness(monkeypatch, video(4)) as running:
        yield running


def meanwhile(h, *texts: str):
    """Send these messages while the next phrase is being recognized."""
    real, left = h.api.get_voice, list(texts)

    async def get_voice(tg, voice_id):
        while left:
            text = left.pop(0)
            message = Message(message_id=9000 + len(left), date=DATE, chat=Chat(id=ALLOWED, type="private"),
                              from_user=User(id=ALLOWED, is_bot=False, first_name="u"), text=text)
            await h.dp.feed_update(h.bot, Update(update_id=9000 + len(left), message=message))
        return await real(tg, voice_id)

    h.api.get_voice = get_voice


def later(monkeypatch, seconds: float = 301):
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + seconds)


def note_input(h) -> None:
    h.say("/note 4")


def test_voice_input_opened_during_recognition_is_not_cancelled_by_the_phrase(h):
    meanwhile(h, "/note 4")

    m, _ = speak(h, "найди борщ")

    assert h.rows(m.id) == CHOICE_ROWS and queries(h) == []
    h.say("моя заметка")
    assert h.api.videos[4]["user_note"] == "моя заметка"


def test_voice_input_cancelled_during_recognition_runs_nothing(h):
    note_input(h)
    meanwhile(h, "/help")

    m, _ = speak(h, "найди борщ")

    assert h.rows(m.id) == CHOICE_ROWS and queries(h) == []
    assert h.api.names("patch_note") == []


def test_voice_question_input_replaced_during_recognition_asks_nothing(h):
    h.say("/ask")
    meanwhile(h, "/note 4")

    m, _ = speak(h, "что приготовить")

    assert h.rows(m.id) == CHOICE_ROWS and h.api.asked == []


def test_voice_after_a_lost_input_timeout_is_not_downloaded(h, monkeypatch):
    note_input(h)
    later(monkeypatch)

    new = send_voice(h)

    assert [h.lines(m.id) for m in new] == [[NOTE_TIMEOUT]] and h.tg.downloads == []


def test_voice_save_after_the_input_deadline_saves_nothing_and_says_so(h, monkeypatch):
    note_input(h)
    m, _ = speak(h, "поздно")
    later(monkeypatch)

    result = h.tap(m.id, SAVE)

    assert h.api.names("patch_note") == []
    assert NOTE_TIMEOUT in [line for x in result.new for line in h.lines(x.id)]


def test_voice_download_failure_does_not_log_the_bot_token(h, caplog):
    caplog.set_level(logging.DEBUG)
    h.tg.stream_error = aiohttp.ClientError("https://api.telegram.org/file/bot123456:ABCDEF/voice/1.oga")

    send_voice(h)

    h.one(FAILED)
    assert "ABCDEF" not in caplog.text


def test_voice_phrase_is_kept_only_for_the_result_ttl(h):
    from app.config import settings

    speak(h, "просто фраза")

    (key,) = [k for k in h.kv.data if "voice:phrase" in k]
    assert h.kv.ttl[key] == settings.voice_result_ttl


def test_voice_button_of_an_expired_phrase_is_stale(h):
    m, _ = speak(h, "просто фраза")
    for key in [k for k in h.kv.data if "voice:phrase" in k]:
        del h.kv.data[key]

    result = h.tap(m.id, FIND)

    assert result.toast == STALE and queries(h) == []


def test_voice_find_button_drops_the_final_dot_so_that_a_number_works(h):
    m, _ = speak(h, "4.")

    h.tap(m.id, FIND)

    assert queries(h) == ["4"]


def test_voice_find_button_with_the_service_down_answers_with_the_error(h):
    m, _ = speak(h, "борщ")
    h.api.errors["search"] = api_error("api_unavailable", 0)

    result = h.tap(m.id, FIND)

    assert "❗ Сервис временно недоступен. Повторите через пару минут." in [
        line for x in result.new for line in h.lines(x.id)]


@pytest.mark.parametrize("reply", [done("борщ"), done(""), {"status": "error", "text": None}], ids=["ok", "empty", "err"])
def test_voice_finished_message_is_no_longer_noted_as_waiting(h, reply):
    h.api.voice_replies = [reply]

    send_voice(h)

    assert not [x for k, x in h.kv.data.items() if k.endswith("voice:waiting") and x]


def test_voice_message_is_noted_as_waiting_while_it_is_recognized(h):
    real, seen = h.api.get_voice, []

    async def get_voice(tg, voice_id):
        seen.append(set(h.kv.data.get("macalla:bot:voice:waiting", set())))
        return await real(tg, voice_id)

    h.api.get_voice = get_voice

    new = send_voice(h)

    assert seen == [{f"{ALLOWED}:{new[0].id}"}]


def test_voice_interrupted_messages_are_closed_with_the_failure_text(h):
    from app.bot import voice
    from app.bot.store import Store

    (m,) = h.say("что угодно")
    store = Store(h.kv)

    async def restart():
        await store.add_waiting(ALLOWED, m.id)
        await voice.close_interrupted(h.bot, store)
        await voice.close_interrupted(h.bot, store)

    h.loop.run_until_complete(restart())

    assert h.lines(m.id) == [FAILED] and h.holding(WORKING) == []
    assert h.loop.run_until_complete(store.take_waiting()) == []


def test_voice_interrupted_messages_are_closed_when_the_bot_starts(monkeypatch):
    from app.bot import voice

    called = []

    async def close(bot, store):
        called.append(True)

    monkeypatch.setattr(voice, "close_interrupted", close)
    with voice_harness(monkeypatch):
        assert called == [True]


def test_voice_choice_text_stays_after_the_recognized_line(h):
    m, _ = speak(h, "просто фраза")

    assert h.lines(m.id)[0] == recognized("просто фраза")


def test_post_voice_failed_audio_store_gives_the_slot_back(api_nodb, monkeypatch, tmp_path):
    import redis.exceptions
    from voice_support import unit_app

    from app.config import settings

    app = unit_app(api_nodb, monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "voice_hour_limit", 1)
    real, failed = app.redis.set, []

    def broken(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise redis.exceptions.ConnectionError("down")
        return real(*args, **kwargs)

    monkeypatch.setattr(app.redis, "set", broken)

    first, second = app.post(), app.post()

    assert (first.status_code, second.status_code) == (503, 202)
