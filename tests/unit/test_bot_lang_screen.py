"""The /language screen, its buttons and toasts, and the line of /help about it."""

import pytest
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_lang_base import (
    RU_BUTTON,
    RU_SUMMARY,
    UK_BUTTON,
    UK_SUMMARY,
    lang_harness,
    russian_left,
    said,
    say,
    table,
    tap,
    ukrainian,
    visible,
)
from unit.test_bot_ux_a_base import OTHER, lines, video

HEAD = "Язык"
ABOUT = "Бот отвечает на языке из первого ряда. Резюме, названия и теги новых видео будут на языке из второго."
TOAST_BOT = "✅ Язык бота изменён"
TOAST_SUMMARY = "✅ Новые видео получат резюме на этом языке"
UNAVAILABLE = "❗ Сервис временно недоступен. Повторите через пару минут."
HELP_LINE = "/language — язык бота и резюме"
NOTE_CANCELLED = "Заметка не сохранена: отменено."


def marked(label: str) -> str:
    return f"• {label}"


def ru_rows(language: str, summary: str) -> list[list[str]]:
    """Return the buttons of the screen of a Russian interface."""
    bot = [marked(x) if code == language else x for code, x in (("ru", RU_BUTTON), ("uk", UK_BUTTON))]
    new = [marked(x) if code == summary else x for code, x in (("ru", RU_SUMMARY), ("uk", UK_SUMMARY))]
    return [bot, new]


def screen(h, code: str | None = None):
    """Send /language and return the message with the screen."""
    new = say(h, "/language", code=code)
    assert len(new) == 1, [m.sent for m in new]
    return new[0]


@pytest.mark.parametrize("summary", ["ru", "uk"])
def test_language_command_shows_the_screen_in_russian_with_the_choices_marked(monkeypatch, summary):
    with lang_harness(monkeypatch, saved=("ru", summary)) as h:
        m = screen(h)

        assert h.lines(m.id) == [HEAD, ABOUT]
        assert h.rows(m.id) == ru_rows("ru", summary)


@pytest.mark.parametrize("summary,column", [("ru", 0), ("uk", 1)])
def test_language_command_in_ukrainian_shows_the_translated_screen(monkeypatch, summary, column):
    with lang_harness(monkeypatch, saved=("uk", summary)) as h:
        m = screen(h)

        head, about = h.lines(m.id)
        assert head in ukrainian(HEAD) and about in ukrainian(ABOUT)
        bot, new = h.rows(m.id)
        assert len(bot) == 2 and bot[1] == marked(UK_BUTTON)
        assert [x.startswith("• ") for x in new] == [column == 0, column == 1]
        assert new[1] == (marked(UK_SUMMARY) if summary == "uk" else UK_SUMMARY)
        assert russian_left(visible(h, [m])) == []


@pytest.mark.parametrize("saved", [("ru", "ru"), ("uk", "uk")])
def test_language_screen_button_labels_fit_20_characters(monkeypatch, saved):
    with lang_harness(monkeypatch, saved=saved) as h:
        m = screen(h)

        assert len(h.labels(m.id)) == 4 and all(len(x) <= 20 for x in h.labels(m.id))


def test_language_tap_ukrainian_bot_saves_only_the_interface_and_redraws_in_ukrainian(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)

        result = tap(h, m.id, UK_BUTTON)

        assert h.api.saved() == ("uk", "ru") and [f for _, f in h.api.patches] == [{"language": "uk"}]
        assert result.toast in ukrainian(TOAST_BOT)
        head, about = h.lines(m.id)
        assert head in ukrainian(HEAD) and about in ukrainian(ABOUT)
        assert h.rows(m.id)[0][1] == marked(UK_BUTTON) and not h.rows(m.id)[0][0].startswith("• ")
        assert russian_left(h.labels(m.id)) == []


def test_language_tap_russian_bot_goes_back_to_russian(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        m = screen(h)
        (russian,) = [x for x in h.rows(m.id)[0] if not x.startswith("• ")]

        result = tap(h, m.id, russian)

        assert h.api.saved() == ("ru", "uk") and result.toast == TOAST_BOT
        assert h.lines(m.id) == [HEAD, ABOUT] and h.rows(m.id) == ru_rows("ru", "uk")


def test_language_tap_ukrainian_bot_sets_the_menu_of_the_chat_in_ukrainian(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)
        before = len(h.tg.chat_menus)

        tap(h, m.id, UK_BUTTON)

        assert len(h.tg.chat_menus) == before + 1
        chat, _, commands = h.tg.chat_menus[-1]
        assert chat == h.uid and dict(commands)["language"] == table("uk")["menu_language"]
        assert all(text == table("uk")[f"menu_{command}"] for command, text in commands)


def test_language_next_message_after_the_change_is_answered_in_the_new_language(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        tap(h, screen(h).id, UK_BUTTON)

        (m,) = say(h, "/help", code="ru")

        assert lines(m.sent) == said("uk", "help")


@pytest.mark.parametrize("before,button,after", [("ru", UK_SUMMARY, "uk"), ("uk", RU_SUMMARY, "ru")])
def test_language_tap_summary_saves_only_the_summary_language(monkeypatch, before, button, after):
    with lang_harness(monkeypatch, saved=("ru", before)) as h:
        m = screen(h)

        result = tap(h, m.id, button)

        assert h.api.saved() == ("ru", after)
        assert [f for _, f in h.api.patches] == [{"summary_language": after}]
        assert result.toast == TOAST_SUMMARY
        assert h.lines(m.id) == [HEAD, ABOUT] and h.rows(m.id) == ru_rows("ru", after)


def test_language_tap_summary_in_a_ukrainian_interface_answers_in_ukrainian(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "ru")) as h:
        m = screen(h)

        result = tap(h, m.id, UK_SUMMARY)

        assert h.api.saved() == ("uk", "uk") and result.toast in ukrainian(TOAST_SUMMARY)
        assert h.rows(m.id)[1][1] == marked(UK_SUMMARY)


@pytest.mark.parametrize("button", [UK_BUTTON, UK_SUMMARY])
def test_language_tap_that_cannot_be_saved_says_so_and_changes_nothing(monkeypatch, button):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)
        h.api.errors["patch_settings"] = api_error("api_unavailable", 0)

        result = tap(h, m.id, button)

        assert result.toast == UNAVAILABLE and h.api.saved() == ("ru", "ru")
        assert h.lines(m.id) == [HEAD, ABOUT] and h.rows(m.id) == ru_rows("ru", "ru")


@pytest.mark.parametrize("button", [marked(RU_BUTTON), marked(RU_SUMMARY)])
def test_language_tap_on_the_chosen_button_keeps_both_settings(monkeypatch, button):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)

        tap(h, m.id, button)

        assert h.api.saved() == ("ru", "ru") and h.rows(m.id) == ru_rows("ru", "ru")


def test_language_tap_changes_the_settings_of_the_one_who_pressed_only(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru"), uid=OTHER) as h:
        h.api.store_languages(ALLOWED, "ru", "ru")

        tap(h, screen(h).id, UK_SUMMARY)

        assert [tg for tg, _ in h.api.patches] == [OTHER]
        assert h.api.saved(OTHER) == ("ru", "uk") and h.api.saved(ALLOWED) == ("ru", "ru")


def test_language_command_during_a_note_input_cancels_it_and_saves_nothing(monkeypatch):
    with lang_harness(monkeypatch, video(4), saved=("ru", "ru")) as h:
        (prompt,) = say(h, "/note 4")

        m = screen(h)

        assert h.lines(prompt.id) == [NOTE_CANCELLED] and h.lines(m.id)[0] == HEAD
        assert h.api.names("patch_note") == []


def test_language_command_from_a_stranger_gets_nothing(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        ignored = say(h, "/language", uid=STRANGER)
        reads = list(h.api.reads)

        shown = screen(h)

        assert ignored == [] and reads == []
        assert h.lines(shown.id)[0] == HEAD


def test_help_in_russian_lists_the_language_command_after_the_tags(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        (m,) = say(h, "/help")

        shown = lines(m.sent)
        assert shown[shown.index("/tags — видео по тегам") + 1] == HELP_LINE


def test_help_in_ukrainian_lists_the_language_command_after_the_tags(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        (m,) = say(h, "/help")

        shown = lines(m.sent)
        after_tags = shown[next(i for i, x in enumerate(shown) if x.startswith("/tags")) + 1]
        assert after_tags in ukrainian(HELP_LINE)
