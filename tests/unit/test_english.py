"""English: the texts, the summary label, the search words and the voice commands."""

import re
import string

import pytest


def fields(template):
    return {f for _, f, _, _ in string.Formatter().parse(template) if f is not None}


def test_english_has_the_keys_and_placeholders_of_russian():
    from app.bot.messages import MESSAGES

    ru, en = MESSAGES["ru"], MESSAGES["en"]
    assert set(en) == set(ru)
    assert {k: fields(v) for k, v in en.items()} == {k: fields(v) for k, v in ru.items()}


def test_english_has_no_cyrillic_outside_the_language_buttons():
    from app.bot.messages import MESSAGES

    assert [k for k, v in MESSAGES["en"].items()
            if not k.startswith("lang_button_") and re.search("[а-яёіїєґ]", v, re.I)] == []


@pytest.mark.parametrize("n,word", [(1, "link"), (2, "links"), (5, "links"), (21, "links")])
def test_english_plural(n, word):
    from app.bot import messages

    messages.use_lang("en")
    try:
        assert messages.plural(n, messages.MESSAGES["en"]["plural_link"]) == word
    finally:
        messages.use_lang("ru")


@pytest.mark.parametrize("label", ["Based on speech", "Based on the description", "Based on speech and description"])
def test_english_source_label_is_left_out_of_the_summary(label):
    from app.db.models import SEARCH_VECTOR
    from app.shared.summary import without_label

    assert without_label(f"{label}: text") == "text"
    assert label in SEARCH_VECTOR


@pytest.mark.parametrize("query,words", [("в волосы", ["волосы"]), ("советы по уборке", ["советы", "уборке"]),
                                         ("find a video about hair", ["hair"])])
def test_search_drops_prepositions_and_command_words(query, words):
    from app.shared.search import query_words

    assert query_words(query)[0] == words


def test_voice_command_words_of_the_three_languages():
    from app.bot.messages import VOICE_ASK, VOICE_FIND

    assert {"найти", "знайти", "find"} <= set(VOICE_FIND) and "ask" in VOICE_ASK


def test_english_summary_is_requested_after_the_data_too():
    from app.worker import pipeline

    assert "английском" in pipeline.IN_LANGUAGE["en"]


def test_the_summary_language_is_repeated_after_the_transcript():
    import inspect

    from app.worker import pipeline

    source = inspect.getsource(pipeline.summarize)
    assert source.index("</transcript>") < source.index("summary, points, title и tags напиши")


@pytest.mark.parametrize("voice,languages", [(False, [None]), (True, [None, "ru", "uk"])])
def test_only_a_voice_message_is_recognized_more_than_once(monkeypatch, voice, languages):
    import sys
    import types

    from app.worker import pipeline

    asked = []

    class Model:
        def __init__(self, *a, **kw):
            pass

        def transcribe(self, audio, language=None, **kw):
            asked.append(language)
            segment = types.SimpleNamespace(text="x", no_speech_prob=0.0, avg_logprob=-0.5)
            return iter([segment]), types.SimpleNamespace(language="ru", language_probability=0.9)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))

    pipeline.transcribe("a.mp3", min_chars=1, limit=5, voice=voice)

    assert asked == languages
