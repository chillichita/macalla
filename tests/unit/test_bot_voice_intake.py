"""Taking a voice message: checks before the download, a caption with a link, waiting, refusals, hints and /help."""

import logging

import aiohttp
import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetFile
from aiogram.types import (
    Audio,
    Chat,
    Message,
    MessageEntity,
    PhotoSize,
    Sticker,
    Update,
    User,
    VideoNote,
)
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_ask_base import DATE
from unit.test_bot_ux_a_base import OTHER, TT, link, video
from unit.test_bot_voice_base import (
    AUDIO,
    FAILED,
    HINT,
    LIMIT,
    PENDING,
    TOO_BIG,
    TOO_LONG,
    UNCLEAR,
    WORKING,
    done,
    recognized,
    send_voice,
    speak,
    voice,
    voice_harness,
)

LINK = TT + "abc"
FILE = {"file_id": "f", "file_unique_id": "u"}
MAX_BYTES = 2097152
SEARCH_HELP = "Чтобы найти видео, тоже: напишите слово или несколько слов."
VOICE_HELP = "Голосовое до 30 секунд: «найди …» ищет, «спроси …» задаёт вопрос по архиву."


@pytest.fixture
def h(monkeypatch):
    with voice_harness(monkeypatch, video(4)) as running:
        yield running


def setting(monkeypatch, name, value):
    from app.config import settings

    monkeypatch.setattr(settings, name, value)


def untouched(h) -> bool:
    return h.tg.downloads == [] and h.api.calls == []


def test_voice_sends_a_working_message_that_becomes_the_recognized_phrase(h):
    m, _ = speak(h, "найди борщ")

    assert h.lines(m.id) == [recognized("найди борщ")]
    assert h.holding(WORKING) == []


def test_voice_downloads_the_file_and_posts_its_bytes_as_the_current_user(h):
    send_voice(h)

    assert h.tg.downloads == ["voice-1"]
    assert h.api.voices == [(ALLOWED, AUDIO)]


def test_voice_polls_the_returned_id_until_it_is_done(h):
    h.api.voice_replies = [PENDING, PENDING, done("найди борщ")]

    new = send_voice(h)

    assert h.api.voice_polls == [(ALLOWED, "v1")] * 3
    assert h.lines(new[0].id) == [recognized("найди борщ")]


def test_voice_of_another_allowed_user_calls_the_api_only_as_that_user(monkeypatch):
    with voice_harness(monkeypatch, video(4), uid=OTHER) as h:
        speak(h, "найди борщ")

        assert h.api.calls and {c[1] for c in h.api.calls} == {OTHER}


def test_voice_recognized_phrase_is_escaped(h):
    m, _ = speak(h, "<b>борщ</b> & суп")

    assert h.lines(m.id)[0] == recognized("<b>борщ</b> & суп")


@pytest.mark.parametrize("phrase", ["найди секретнаясвёкла", "секретнаясвёкла"], ids=["search", "choice"])
def test_voice_recognized_phrase_does_not_reach_the_logs(h, caplog, phrase):
    caplog.set_level(logging.DEBUG)

    m, _ = speak(h, phrase)

    assert recognized(phrase) in h.lines(m.id)
    assert "секретнаясвёкла" not in caplog.text


def test_voice_from_a_stranger_is_silent_and_not_downloaded(h):
    new = send_voice(h, uid=STRANGER)

    assert new == [] and untouched(h)


def test_voice_in_a_group_is_silent_and_not_downloaded(h):
    message = Message(message_id=1, date=DATE, chat=Chat(id=-5, type="group"),
                      from_user=User(id=ALLOWED, is_bot=False, first_name="u"), voice=voice())

    h._feed(Update(update_id=1, message=message))

    assert h.tg.new == [] and untouched(h)


@pytest.mark.parametrize("kw", [{"duration": 30}, {"size": MAX_BYTES}], ids=["30_seconds", "2_megabytes"])
def test_voice_at_the_limits_is_recognized(h, kw):
    send_voice(h, **kw)

    assert h.api.voices == [(ALLOWED, AUDIO)]


@pytest.mark.parametrize(
    "kw,text",
    [({"duration": 31}, TOO_LONG), ({"size": MAX_BYTES + 1}, TOO_BIG)],
    ids=["31_seconds", "over_2_megabytes"],
)
def test_voice_over_a_limit_is_refused_before_the_download(h, kw, text):
    new = send_voice(h, **kw)

    assert [h.lines(m.id) for m in new] == [[text]]
    assert untouched(h)


@pytest.mark.parametrize(
    "name,value,kw",
    [("voice_max_seconds", 10, {"duration": 11}), ("voice_max_bytes", 100, {"size": 101})],
    ids=["seconds", "bytes"],
)
def test_voice_limits_before_the_download_follow_the_settings(h, monkeypatch, name, value, kw):
    setting(monkeypatch, name, value)

    new = send_voice(h, **kw)

    assert len(new) == 1 and h.lines(new[0].id) != [WORKING]
    assert untouched(h)


def test_voice_of_unknown_size_refused_by_the_api_says_it_is_too_big(h):
    h.api.errors["post_voice"] = api_error("voice_too_large", 413)

    send_voice(h, size=None)

    assert h.tg.downloads == ["voice-1"]
    h.one(TOO_BIG)
    assert h.holding(WORKING) == [] and h.api.voice_polls == []


def test_voice_over_the_hour_limit_says_when_the_next_one_may_be_sent(h):
    h.api.errors["post_voice"] = api_error("voice_limit", 429, 900)

    send_voice(h)

    h.one(LIMIT)
    assert h.holding(WORKING) == [] and h.api.voice_polls == []


@pytest.mark.parametrize(
    "code,status",
    [("queue_unavailable", 503), ("rate_limiter_unavailable", 503), ("api_unavailable", 0), ("internal_error", 500)],
)
def test_voice_service_failure_on_sending_says_it_failed(h, code, status):
    h.api.errors["post_voice"] = api_error(code, status)

    send_voice(h)

    h.one(FAILED)
    assert h.holding(WORKING) == [] and h.api.voice_polls == []


@pytest.mark.parametrize(
    "where,error",
    [("get_file_error", TelegramNetworkError(method=GetFile(file_id="f"), message="down")),
     ("stream_error", aiohttp.ClientError("down"))],
    ids=["get_file", "stream"],
)
def test_voice_download_failure_says_it_failed_and_posts_nothing(h, where, error):
    setattr(h.tg, where, error)

    send_voice(h)

    h.one(FAILED)
    assert h.holding(WORKING) == [] and h.api.voices == []


def test_voice_recognition_error_says_it_failed(h):
    h.api.voice_replies = [PENDING, {"status": "error", "text": None}]

    send_voice(h)

    h.one(FAILED)
    assert h.holding(WORKING) == [] and h.api.searched == [] and h.api.asked == []


@pytest.mark.parametrize("text", ["", "   "], ids=["empty", "blank"])
def test_voice_without_speech_says_it_could_not_be_made_out(h, text):
    h.api.voice_replies = [done(text)]

    send_voice(h)

    m = h.one(UNCLEAR)
    assert h.labels(m.id) == [] and h.holding(WORKING) == []
    assert h.api.searched == [] and h.api.asked == []


def test_voice_gives_up_when_the_wait_is_over(h, monkeypatch):
    setting(monkeypatch, "bot_voice_wait", 0)
    h.api.voice_replies = [PENDING]

    send_voice(h)

    h.one(FAILED)
    assert h.holding(WORKING) == []


@pytest.mark.parametrize("code,status", [("api_unavailable", 0), ("not_found", 404)], ids=["unreachable", "expired"])
def test_voice_polling_that_keeps_failing_says_it_failed(h, monkeypatch, code, status):
    setting(monkeypatch, "bot_voice_wait", 1)
    h.api.errors["get_voice"] = api_error(code, status)

    send_voice(h)

    h.one(FAILED)
    assert h.holding(WORKING) == []


@pytest.mark.parametrize(
    "extra",
    [{"caption": f"смотри {LINK}"},
     {"caption": "тут", "caption_entities": [MessageEntity(type="text_link", offset=0, length=3, url=LINK)]},
     {"caption": LINK, "duration": 600}],
    ids=["plain", "hidden", "long_voice"],
)
def test_voice_with_a_link_in_the_caption_is_taken_as_a_link_without_recognition(h, extra):
    h.api.links = [link(13)]

    send_voice(h, **extra)

    assert h.api.names("post_link") == [("post_link", ALLOWED, LINK)]
    assert h.tg.downloads == [] and h.api.voices == [] and h.holding(WORKING) == []


@pytest.mark.parametrize(
    "content",
    [{"audio": Audio(**FILE, duration=1)},
     {"video_note": VideoNote(**FILE, length=1, duration=1)},
     {"photo": [PhotoSize(**FILE, width=1, height=1)]},
     {"sticker": Sticker(**FILE, type="regular", width=1, height=1, is_animated=False, is_video=False)}],
    ids=["audio_file", "video_note", "photo", "sticker"],
)
def test_other_media_gets_the_hint_that_names_voice_and_is_not_recognized(h, content):
    new = h.send(**content)

    assert [h.lines(m.id) for m in new] == [[HINT]]
    assert untouched(h)


def test_help_explains_voice_commands_right_after_the_search_line(h):
    (m,) = h.say("/help")

    shown = h.lines(m.id)
    assert shown[shown.index(SEARCH_HELP) + 1 :] == [VOICE_HELP]
