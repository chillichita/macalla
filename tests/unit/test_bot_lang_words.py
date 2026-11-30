"""Words the bot recognizes in both languages: bottom buttons, thanks, greetings and voice commands."""

import pytest

from unit.test_bot_lang_base import (
    label,
    lang_harness,
    said,
    say,
    speak,
    table,
    tap,
)
from unit.test_bot_ux_a_base import VID, lines, video

# (interface language, language of the pressed bottom button); the Russian pair has its own older tests.
PAIRS = [("ru", "uk"), ("uk", "ru"), ("uk", "uk")]
FIND_WORDS = ["найди", "покажи", "знайди"]
ASK_WORDS = ["спроси", "подскажи", "спитай", "запитай", "підкажи"]


@pytest.fixture(params=["ru", "uk"])
def both(request, monkeypatch):
    """The running bot with each interface language in turn."""
    saved = (request.param, request.param)
    with lang_harness(monkeypatch, video(VID), saved=saved) as running:
        running.lang = request.param
        yield running


@pytest.mark.parametrize("interface,pressed", PAIRS)
def test_bottom_archive_button_of_either_language_opens_the_archive(monkeypatch, interface, pressed):
    with lang_harness(monkeypatch, video(VID), saved=(interface, interface)) as h:
        (m,) = say(h, table(pressed)["btn_archive"])

        assert h.lines(m.id)[0] == said(interface, "results_head_all", total=1)[0]
        assert h.api.searched == [] and h.api.names("post_link") == []


@pytest.mark.parametrize("interface,pressed", PAIRS)
def test_bottom_tags_button_of_either_language_opens_the_tags(monkeypatch, interface, pressed):
    with lang_harness(monkeypatch, video(VID), saved=(interface, interface)) as h:
        h.api.extra["tags"] = [{"name": "суп", "count": 4}]

        (m,) = say(h, table(pressed)["btn_by_tags"])

        assert h.lines(m.id)[0] == said(interface, "index_head", total=1)[0]
        assert h.api.searched == [] and h.api.names("list_tags")


@pytest.mark.parametrize("interface,pressed", PAIRS)
def test_old_find_button_of_either_language_opens_the_find_screen(monkeypatch, interface, pressed):
    with lang_harness(monkeypatch, video(VID), saved=(interface, interface)) as h:
        (m,) = say(h, table(pressed)["btn_find"])

        assert lines(m.sent) == said(interface, "find_prompt") + said(interface, "find_meta")
        keys = [b.text for b in m.markup.keyboard[0]]
        assert keys == [table(interface)["btn_archive"], table(interface)["btn_by_tags"]]
        assert h.api.searched == []


@pytest.mark.parametrize("interface,pressed", [("ru", "uk"), ("uk", "ru")])
@pytest.mark.parametrize("key", ["btn_archive", "btn_by_tags"])
def test_bottom_button_of_the_other_language_during_a_note_is_not_saved(monkeypatch, interface, pressed, key):
    with lang_harness(monkeypatch, video(VID), saved=(interface, interface)) as h:
        h.api.extra["tags"] = []
        (prompt,) = say(h, f"/note {VID}")

        say(h, table(pressed)[key])

        assert h.api.names("patch_note") == []
        assert h.lines(prompt.id) == said(interface, "note_cancel", id=VID)


@pytest.mark.parametrize(
    "word,key",
    [("спасибо", "thanks_reply"), ("дякую", "thanks_reply"), ("привет", "greeting_reply"),
     ("привіт", "greeting_reply"), ("Здравствуйте!", "greeting_reply"), ("thanks", "thanks_reply")],
)
def test_thanks_and_greetings_of_both_languages_are_answered_in_the_interface_language(both, word, key):
    (m,) = say(both, word)

    assert lines(m.sent) == said(both.lang, key)
    bare = word.lower().rstrip("!")
    assert both.labels(m.id) == [label(both.lang, "label_search_word", word=bare)]
    assert both.api.searched == []


@pytest.mark.parametrize("word", ["дякую", "спасибо"])
def test_search_word_button_in_ukrainian_searches_the_word(monkeypatch, word):
    with lang_harness(monkeypatch, video(VID), saved=("uk", "uk")) as h:
        (m,) = say(h, word)

        tap(h, m.id, label("uk", "label_search_word", word=word))

        assert [q for _, q, _ in h.api.searched] == [word]
        assert h.lines(m.id)[0] == said("uk", "results_head_q", q=word, total=1)[0]


@pytest.mark.parametrize("word", FIND_WORDS)
def test_voice_find_word_of_either_language_searches_at_once(both, word):
    m, _ = speak(both, f"{word.capitalize()}, борщ")

    assert [q.strip(" ,.") for _, q, _ in both.api.searched] == ["борщ"] and both.api.asked == []
    assert both.lines(m.id) == said(both.lang, "voice_recognized", text=f"{word.capitalize()}, борщ")


@pytest.mark.parametrize("word", ASK_WORDS)
def test_voice_ask_word_of_either_language_asks_at_once(both, word):
    phrase = f"{word.capitalize()}, что приготовить"

    m, _ = speak(both, phrase)

    assert [q.strip(" ,.") for _, q in both.api.asked] == ["что приготовить"] and both.api.searched == []
    assert both.lines(m.id) == said(both.lang, "voice_recognized", text=phrase)


@pytest.mark.parametrize(
    "word,key",
    [(w, "voice_repeat_find") for w in FIND_WORDS] + [(w, "voice_repeat_ask") for w in ASK_WORDS],
)
def test_voice_command_word_alone_asks_to_repeat_in_the_interface_language(both, word, key):
    m, more = speak(both, f"{word}.")

    expected = said(both.lang, "voice_recognized", text=f"{word}.") + said(both.lang, key)
    assert both.lines(m.id) == expected and more == []
    assert both.api.searched == [] and both.api.asked == []
