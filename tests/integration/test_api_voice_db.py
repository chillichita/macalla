"""Voice messages with real users in Postgres: the queued user id, isolation and nothing stored in the database."""

import pytest
from api_support import TG_A, TG_B
from voice_support import VoiceApp, error_code

SECRET = "секретнаяфраза про свёклу"


@pytest.fixture
def app(api, monkeypatch, tmp_path):
    return VoiceApp(api, monkeypatch, tmp_path)


def tables(api) -> list[str]:
    q = "select table_name from information_schema.tables where table_schema='public' and table_name<>'alembic_version'"
    return [row[0] for row in api.sql(q)]


def test_post_voice_queues_the_database_id_of_the_caller(app):
    voice_id = app.accept(tg=TG_A)

    assert app.target() == (app.api.user_id(TG_A), voice_id)


def test_voice_recognition_stores_nothing_in_the_database_but_the_user(app):
    voice_id = app.accept()
    app.speech.say(SECRET)
    app.recognize()

    result = app.get(voice_id).json()

    counts = {t: app.api.count(t) for t in tables(app.api)}
    assert result == {"status": "done", "text": SECRET}
    assert counts.pop("users") == 1
    assert counts and set(counts.values()) == {0}
    assert app.api.count("users x", "x::text like :m", m=f"%{SECRET}%") == 0


def test_get_voice_of_another_registered_user_is_404_not_found(app):
    app.api.user_id(TG_B)
    voice_id = app.accept(tg=TG_A)
    app.recognize()

    r = app.get(voice_id, tg=TG_B)

    assert r.status_code == 404 and error_code(r) == "not_found", r.text
