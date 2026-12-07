"""The recognition job app.worker.voice.recognize: the text, the audio and temporary files, limits and failures."""

import logging
import threading
from types import SimpleNamespace

import pytest
from conftest import read
from voice_support import AUDIO, Clock, unit_app

SECRET = "секретнаяфраза про свёклу"


@pytest.fixture
def app(api_nodb, monkeypatch, tmp_path):
    from sqlalchemy.engine import Engine

    from app.config import settings

    # Any use of the database must fail, because nothing about a voice message is stored there.
    def no_database(*args, **kwargs):
        raise AssertionError("the voice job must not use the database")

    monkeypatch.setattr(Engine, "connect", no_database)
    monkeypatch.setattr(settings, "voice_whisper_model", "model-under-test")
    return unit_app(api_nodb, monkeypatch, tmp_path)


def recognized(app, *texts, silence=0.0) -> dict:
    """Post a voice message, recognize it as these segments and return what the API then answers."""
    voice_id = app.accept()
    app.speech.say(*texts, silence=silence)
    app.recognize()
    return app.get(voice_id).json()


def test_recognize_success_makes_the_result_done_with_the_text(app):
    result = recognized(app, "найди борщ")

    assert result == {"status": "done", "text": "найди борщ"}


def test_recognize_joins_the_segments(app):
    result = recognized(app, " спроси что", "приготовить ")

    assert result["text"] == "спроси что приготовить"


@pytest.mark.parametrize("word", ["да", "Суп", "щи", "я"])
def test_recognize_keeps_a_short_word(app, word):
    result = recognized(app, word)

    assert result == {"status": "done", "text": word}


@pytest.mark.parametrize("texts,silence", [((), 0.0), (("Спасибо за просмотр",), 0.9)], ids=["no_segments", "silence"])
def test_recognize_without_speech_is_done_with_empty_text(app, texts, silence):
    result = recognized(app, *texts, silence=silence)

    assert result["status"] == "done" and not result["text"]


def test_recognize_gives_the_posted_audio_to_the_configured_whisper_model(app):
    recognized(app, "борщ")

    assert app.speech.heard and {heard for _, heard in app.speech.heard} == {AUDIO}
    assert any("model-under-test" in args for args in app.speech.models)


def _segment(text, logprob):
    return SimpleNamespace(text=text, no_speech_prob=0.0, avg_logprob=logprob)


@pytest.mark.parametrize("ru,uk,expected", [(-0.8, -0.4, "знайди"), (-0.3, -0.6, "найди")], ids=["uk", "ru"])
def test_recognize_keeps_the_more_confident_of_russian_and_ukrainian(app, ru, uk, expected):
    app.speech.by_language = {"ru": [_segment("найди", ru)], "uk": [_segment("знайди", uk)]}
    # Short phrases are often detected as some other language.
    app.speech.detected = ("pl", 0.9)
    voice_id = app.accept()

    app.recognize()

    assert app.get(voice_id).json()["text"] == expected and app.speech.languages == [None, "ru", "uk"]


def test_recognize_keeps_english_when_the_model_is_sure_of_it(app):
    app.speech.detected = ("en", 0.9)

    result = recognized(app, "find borsch")

    assert result["text"] == "find borsch" and app.speech.languages == [None]


def test_recognize_keeps_the_voice_filter_on_in_every_pass(app):
    app.speech.detected = ("pl", 0.9)

    recognized(app, "знайди борщ")

    assert app.speech.vad == [True, True, True]


def test_recognize_reuses_the_pipeline_instead_of_loading_whisper_itself():
    source = read("app/worker/voice.py")

    assert "pipeline" in source
    assert "faster_whisper" not in source and "WhisperModel" not in source


def test_recognize_removes_the_audio_from_redis_before_recognizing(app):
    seen = []
    app.speech.during = lambda: seen.append(app.redis.holding(AUDIO))

    recognized(app, "борщ")

    assert seen and all(held == [] for held in seen)


def test_recognize_does_not_return_the_text_to_the_queue(app):
    app.accept()
    app.speech.say(SECRET)

    returned = app.recognize()

    assert app.speech.heard and SECRET not in str(returned)


def test_recognize_keeps_the_text_out_of_the_logs(app, caplog, capsys):
    caplog.set_level(logging.DEBUG)

    result = recognized(app, SECRET)

    printed = capsys.readouterr()
    assert result["text"] == SECRET
    assert SECRET not in caplog.text + printed.out + printed.err


def test_recognize_success_removes_its_temporary_files(app):
    recognized(app, "борщ")

    (path,) = {path for path, _ in app.speech.heard}
    assert path.is_relative_to(app.speech.base)
    assert app.speech.leftovers() == []


def test_recognize_without_speech_removes_its_temporary_files(app):
    recognized(app)

    assert app.speech.heard and app.speech.leftovers() == []


def test_recognize_whisper_failure_makes_the_result_an_error(app):
    voice_id = app.accept()
    app.speech.error = RuntimeError("boom")

    app.recognize_failing()

    result = app.get(voice_id).json()
    assert result["status"] == "error" and not result["text"]


def test_recognize_whisper_failure_leaves_no_audio_and_no_temporary_file(app):
    app.accept()
    app.speech.error = RuntimeError("boom")

    app.recognize_failing()

    assert app.speech.heard
    assert app.speech.leftovers() == [] and app.redis.holding(AUDIO) == []


def test_recognize_failure_to_store_the_result_still_removes_the_temporary_file(app):
    app.accept()
    app.speech.during = lambda: setattr(app.redis, "down", True)

    app.recognize_failing()

    assert app.speech.heard and app.speech.leftovers() == []


def test_recognize_stops_at_its_own_time_limit_and_cleans_up(app, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "voice_transcribe_timeout", 0.2)
    monkeypatch.setattr(settings, "transcribe_timeout", 600)
    voice_id = app.accept()
    release, finished = threading.Event(), []

    def hang():
        release.wait(5)
        finished.append(True)

    app.speech.during = hang
    try:
        app.recognize_failing()
        still_running = finished == []
        result = app.get(voice_id).json()
        left = app.speech.leftovers()
    finally:
        release.set()

    assert still_running, "the job waited for the recognition past voice_transcribe_timeout"
    assert result["status"] == "error" and left == []


def test_recognize_expired_audio_is_not_recognized(app, monkeypatch):
    clock = Clock(monkeypatch)
    voice_id = app.accept()
    clock.advance(121)

    app.recognize_failing()

    assert app.speech.heard == [] and app.speech.leftovers() == []
    assert app.get(voice_id).json().get("status") != "done"


def test_recognize_missing_audio_is_not_recognized(app):
    app.accept()
    app.redis.data.clear()

    app.recognize_failing()

    assert app.speech.heard == [] and app.speech.leftovers() == []


@pytest.mark.parametrize("ttl", [600, 40], ids=["default", "setting"])
def test_recognize_result_lives_for_the_result_ttl_after_recognition(app, monkeypatch, ttl):
    from app.config import settings

    monkeypatch.setattr(settings, "voice_result_ttl", ttl)
    clock = Clock(monkeypatch)
    voice_id = app.accept()
    clock.advance(30)
    app.recognize()

    clock.advance(ttl - 5)
    before = app.get(voice_id)
    clock.advance(6)
    after = app.get(voice_id)

    assert before.status_code == 200 and before.json()["status"] == "done", before.text
    assert after.status_code == 404, after.text


def test_recognize_result_can_be_read_more_than_once(app):
    voice_id = app.accept()
    app.recognize()

    first, second = app.get(voice_id).json(), app.get(voice_id).json()

    assert first == second and first["status"] == "done"
