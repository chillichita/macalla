"""Voice messages while the bot waits for a note, a tag or a question."""

import pytest
from aiogram.types import Audio, PhotoSize, Sticker
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import video
from unit.test_bot_voice_base import (
    CANCEL,
    CANCELLED,
    SAVE,
    SAVE_ROWS,
    STALE,
    TOO_LONG,
    UNCLEAR,
    asked,
    done,
    queries,
    recognized,
    send_voice,
    speak,
    voice_harness,
)

KINDS = ["note", "tag"]
METHOD = {"note": "patch_note", "tag": "patch_tags"}
QUESTION = {"note": "Сохранить это в заметку #4?", "tag": "Добавить это в теги #4?"}
SAVED = {"note": "✅ Заметка сохранена для #4", "tag": "✅ Добавлено к #4"}
WAITING = {
    "note": "Жду текст заметки для #4. Напишите или скажите его, либо нажмите «Отмена» выше.",
    "tag": "Жду тег для #4. Напишите или скажите его, либо нажмите «Отмена» выше.",
    "question": "Жду вопрос. Напишите или скажите его, либо нажмите «Отмена» выше.",
}
UNAVAILABLE = (
    "❗ Не удалось сохранить заметку для #4: сервис временно недоступен. Пришлите текст ещё раз через пару минут."
)
FILE = {"file_id": "f", "file_unique_id": "u"}
MEDIA = {
    "photo": {"photo": [PhotoSize(**FILE, width=1, height=1)]},
    "audio": {"audio": Audio(**FILE, duration=1)},
    "sticker": {"sticker": Sticker(**FILE, type="regular", width=1, height=1, is_animated=False, is_video=False)},
}


@pytest.fixture
def h(monkeypatch):
    with voice_harness(monkeypatch, video(4), video(5, title="Суп")) as running:
        yield running


def card(h, vid: int = 4) -> int:
    # No word matches, so a number search shows the card itself.
    h.api.hits[str(vid)] = []
    return h.say(str(vid))[-1].id


def prompt_from(h, on: int, kind: str) -> int:
    """Start an input from the card message and return the id of its prompt."""
    if kind == "note":
        (prompt,) = h.tap(on, "Заметка").new
    else:
        h.tap(on, "Теги (2)")
        (prompt,) = h.tap(on, "+ Добавить").new
    return prompt.id


def open_input(h, kind: str) -> int:
    return prompt_from(h, card(h), kind)


def open_note_action(h, action: str, note: str = "старая") -> int:
    h.api.videos[4]["user_note"] = note
    on = card(h)
    h.tap(on, "Заметка")
    (prompt,) = h.tap(on, action).new
    return prompt.id


def saved(h) -> list:
    return h.api.names("patch_note") + h.api.names("patch_tags")


@pytest.mark.parametrize("kind", KINDS)
def test_voice_during_an_input_offers_to_save_the_phrase_and_saves_nothing_yet(h, kind):
    prompt = open_input(h, kind)
    before = len(h.api.searched)

    m, more = speak(h, "острый борщ")

    assert h.lines(m.id) == [recognized("острый борщ"), QUESTION[kind]]
    assert h.rows(m.id) == SAVE_ROWS and more == []
    assert saved(h) == [] and queries(h, before) == [] and h.api.asked == []
    assert h.rows(prompt) == [[CANCEL]]


@pytest.mark.parametrize("phrase", ["найди борщ", "спроси что приготовить", "Найди", "Спроси"])
@pytest.mark.parametrize("kind", KINDS)
def test_voice_command_word_during_an_input_is_offered_for_saving_not_run(h, kind, phrase):
    open_input(h, kind)
    before = len(h.api.searched)

    m, more = speak(h, phrase)

    assert h.lines(m.id)[-1] == QUESTION[kind] and h.rows(m.id) == SAVE_ROWS
    assert more == [] and queries(h, before) == [] and h.api.asked == []


def test_voice_save_writes_the_phrase_as_a_new_note_with_its_final_dot(h):
    open_input(h, "note")
    m, _ = speak(h, "Купить свёклу.")

    h.tap(m.id, SAVE)

    assert h.api.names("patch_note") == [("patch_note", ALLOWED, 4, "Купить свёклу.")]


@pytest.mark.parametrize("action,expected", [("Дописать", "старая\nновая"), ("Заменить", "новая")])
def test_voice_save_appends_or_replaces_as_the_open_input_says(h, action, expected):
    open_note_action(h, action)
    m, _ = speak(h, "новая")

    h.tap(m.id, SAVE)

    assert h.api.videos[4]["user_note"] == expected


@pytest.mark.parametrize("kind", KINDS)
def test_voice_save_confirms_as_a_typed_text_does(h, kind):
    open_input(h, kind)
    m, _ = speak(h, "острое")

    h.tap(m.id, SAVE)

    shown = [line for x in h.tg.msgs.values() for line in h.lines(x.id)]
    assert any(line.startswith(SAVED[kind]) for line in shown), shown


@pytest.mark.parametrize("kind", KINDS)
def test_voice_save_closes_the_input(h, kind):
    open_input(h, kind)
    m, _ = speak(h, "острое")
    h.tap(m.id, SAVE)

    h.say("борщ")

    assert len(h.api.names(METHOD[kind])) == 1 and queries(h)[-1] == "борщ"


@pytest.mark.parametrize(
    "phrase,added",
    [("Острое.", ["острое"]), ("острое, быстрое.", ["острое", "быстрое"]), ("python 3.12.", ["python 3.12"])],
    ids=["one", "two", "inner_dot"],
)
def test_voice_save_of_a_tag_drops_only_the_final_dot(h, phrase, added):
    open_input(h, "tag")
    m, _ = speak(h, phrase)

    h.tap(m.id, SAVE)

    assert h.api.videos[4]["user_tags"] == ["суп", *added]


def test_voice_save_failure_explains_it_and_keeps_the_input_open(h):
    open_input(h, "note")
    m, _ = speak(h, "новая")
    h.api.errors["patch_note"] = api_error("internal_error", 500)

    h.tap(m.id, SAVE)
    h.one(UNAVAILABLE)
    del h.api.errors["patch_note"]
    h.say("ещё раз")

    assert h.api.videos[4]["user_note"] == "ещё раз"


@pytest.mark.parametrize("kind", KINDS)
def test_voice_during_an_input_keeps_it_open_for_typed_text(h, kind):
    open_input(h, kind)
    speak(h, "из голоса")

    h.say("набранное")

    (call,) = h.api.names(METHOD[kind])
    assert "набранное" in str(call) and "из голоса" not in str(call)


@pytest.mark.parametrize("kind", KINDS)
def test_voice_cancel_under_the_phrase_saves_nothing(h, kind):
    open_input(h, kind)
    m, _ = speak(h, "лишнее")

    h.tap(m.id, CANCEL)

    assert h.lines(m.id) == [CANCELLED] and h.labels(m.id) == []
    assert saved(h) == []


@pytest.mark.parametrize("kind", KINDS)
def test_voice_save_pressed_twice_saves_once_and_says_the_buttons_are_old(h, kind):
    open_input(h, kind)
    m, _ = speak(h, "острое")
    old = h.tg.msgs[m.id].markup
    h.tap(m.id, SAVE)
    h.tg.msgs[m.id].markup = old

    result = h.tap(m.id, SAVE)

    assert result.toast == STALE and len(h.api.names(METHOD[kind])) == 1


def test_voice_save_pressed_after_its_cancel_is_stale_and_saves_nothing(h):
    open_input(h, "note")
    m, _ = speak(h, "лишнее")
    old = h.tg.msgs[m.id].markup
    h.tap(m.id, CANCEL)
    h.tg.msgs[m.id].markup = old

    result = h.tap(m.id, SAVE)

    assert result.toast == STALE and saved(h) == []


def test_voice_save_after_the_input_was_cancelled_at_its_prompt_saves_nothing(h):
    prompt = open_input(h, "note")
    m, _ = speak(h, "лишнее")
    h.tap(prompt, CANCEL)

    # The bot may also have removed the buttons by now, which is as good.
    if SAVE in h.labels(m.id):
        h.tap(m.id, SAVE)

    assert saved(h) == []


@pytest.mark.parametrize("kind", KINDS)
def test_voice_save_under_an_old_phrase_never_writes_into_an_input_for_another_video(h, kind):
    other = card(h, 5)
    open_input(h, kind)
    m, _ = speak(h, "для четвёртого")
    prompt_from(h, other, kind)

    if SAVE in h.labels(m.id):
        h.tap(m.id, SAVE)

    assert saved(h) == []


def test_voice_save_after_lost_state_saves_nothing(h):
    open_input(h, "note")
    m, _ = speak(h, "лишнее")
    h.clear_state()
    h.kv.data.clear()

    h.tap(m.id, SAVE)

    assert saved(h) == []


@pytest.mark.parametrize("kind", KINDS)
def test_voice_without_speech_during_an_input_keeps_it_open(h, kind):
    open_input(h, kind)
    h.api.voice_replies = [done("")]

    send_voice(h)
    h.one(UNCLEAR)
    h.say("набранное")

    assert len(h.api.names(METHOD[kind])) == 1


def test_voice_too_long_during_a_note_input_is_refused_and_the_input_stays_open(h):
    open_input(h, "note")

    new = send_voice(h, duration=31)
    shown = [h.lines(m.id) for m in new]
    h.say("набранное")

    assert shown == [[TOO_LONG]] and h.tg.downloads == []
    assert h.api.videos[4]["user_note"] == "набранное"


def test_voice_during_a_question_input_asks_the_phrase_at_once(h):
    (prompt,) = h.say("/ask")

    m, more = speak(h, "что приготовить на ужин")

    assert asked(h) == ["что приготовить на ужин"] and h.api.searched == []
    assert h.lines(m.id) == [recognized("что приготовить на ужин")] and h.labels(m.id) == []
    assert len(more) == 1 and CANCEL not in h.labels(prompt.id)


def test_voice_search_word_during_a_question_input_is_asked_not_searched(h):
    h.say("/ask")

    speak(h, "найди борщ")

    assert len(asked(h)) == 1 and "борщ" in asked(h)[0]
    assert h.api.searched == []


def test_voice_ends_the_question_input_after_one_question(h):
    h.say("/ask")
    speak(h, "что приготовить")

    h.say("борщ")

    assert asked(h) == ["что приготовить"] and queries(h) == ["борщ"]


@pytest.mark.parametrize("media", MEDIA)
@pytest.mark.parametrize("kind", KINDS)
def test_other_media_during_an_input_asks_to_write_or_say_it(h, kind, media):
    open_input(h, kind)

    (answer,) = h.send(**MEDIA[media])

    assert h.lines(answer.id) == [WAITING[kind]] and h.tg.downloads == []


@pytest.mark.parametrize("media", MEDIA)
def test_other_media_during_a_question_input_asks_to_write_or_say_it(h, media):
    h.say("/ask")

    (answer,) = h.send(**MEDIA[media])

    assert h.lines(answer.id) == [WAITING["question"]] and h.tg.downloads == []
