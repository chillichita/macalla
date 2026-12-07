"""The /language screen, its buttons and toasts, and the line of /help about it."""

import pytest
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_lang_base import (
    EN_BUTTON,
    RU_BUTTON,
    UK_BUTTON,
    lang_harness,
    said,
    say,
    table,
    tap,
    ukrainian,
)
from unit.test_bot_ux_a_base import OTHER, lines, video

HEAD = "Язык"
ABOUT = "Бот отвечает на этом языке, и на нём же пишутся резюме, названия и теги новых видео."
TOAST = "✅ Язык изменён"
UNAVAILABLE = "❗ Сервис временно недоступен. Повторите через пару минут."
HELP_LINE = "/language — язык бота и новых резюме"
NOTE_CANCELLED = "Заметка не сохранена: отменено."


def marked(label: str) -> str:
    return f"• {label}"


def ru_rows(language: str) -> list[list[str]]:
    """Return the buttons of the screen of a Russian interface."""
    codes = (("ru", RU_BUTTON), ("uk", UK_BUTTON), ("en", EN_BUTTON))
    return [[marked(x) if code == language else x for code, x in codes]]


def screen(h, code: str | None = None):
    """Send /language and return the message with the screen."""
    new = say(h, "/language", code=code)
    assert len(new) == 1, [m.sent for m in new]
    return new[0]


def test_language_command_shows_one_row_of_three_languages(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)

        assert h.lines(m.id) == [HEAD, ABOUT]
        assert h.rows(m.id) == ru_rows("ru")


def test_language_command_in_ukrainian_shows_the_translated_screen(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        m = screen(h)

        head, about = h.lines(m.id)
        assert head in ukrainian(HEAD) and about in ukrainian(ABOUT)
        assert h.rows(m.id) == [[RU_BUTTON, marked(UK_BUTTON), EN_BUTTON]]


@pytest.mark.parametrize("button,code", [(UK_BUTTON, "uk"), (EN_BUTTON, "en")])
def test_language_tap_saves_both_settings_and_redraws(monkeypatch, button, code):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)

        result = tap(h, m.id, button)

        assert h.api.saved() == (code, code)
        assert [f for _, f in h.api.patches] == [{"language": code, "summary_language": code}]
        assert result.toast == said(code, "toast_lang_bot")[0]
        assert h.lines(m.id) == said(code, "language_screen")
        assert marked(button) in h.rows(m.id)[0]
        (sent,) = result.new
        assert h.lines(sent.id) == said(code, "toast_lang_bot")


def test_language_tap_russian_bot_goes_back_to_russian(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        m = screen(h)

        result = tap(h, m.id, RU_BUTTON)

        assert h.api.saved() == ("ru", "ru") and result.toast == TOAST
        assert h.lines(m.id) == [HEAD, ABOUT] and h.rows(m.id) == ru_rows("ru")


def test_language_tap_sets_the_menu_of_the_chat(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)
        before = len(h.tg.chat_menus)

        tap(h, m.id, UK_BUTTON)

        assert len(h.tg.chat_menus) == before + 1
        chat, _, commands = h.tg.chat_menus[-1]
        assert chat == h.uid and all(text == table("uk")[f"menu_{command}"] for command, text in commands)


def test_language_next_message_after_the_change_is_answered_in_the_new_language(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        tap(h, screen(h).id, EN_BUTTON)

        (m,) = say(h, "/help", code="ru")

        assert lines(m.sent) == said("en", "help")


def test_language_tap_that_cannot_be_saved_says_so_and_changes_nothing(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)
        h.api.errors["patch_settings"] = api_error("api_unavailable", 0)

        result = tap(h, m.id, UK_BUTTON)

        assert result.toast == UNAVAILABLE and h.api.saved() == ("ru", "ru")
        assert h.lines(m.id) == [HEAD, ABOUT] and h.rows(m.id) == ru_rows("ru")


def test_language_tap_on_the_chosen_button_keeps_both_settings(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen(h)

        tap(h, m.id, marked(RU_BUTTON))

        assert h.api.saved() == ("ru", "ru") and h.rows(m.id) == ru_rows("ru")


def test_language_tap_changes_the_settings_of_the_one_who_pressed_only(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru"), uid=OTHER) as h:
        h.api.store_languages(ALLOWED, "ru", "ru")

        tap(h, screen(h).id, UK_BUTTON)

        assert {tg for tg, _ in h.api.patches} == {OTHER}
        assert h.api.saved(OTHER) == ("uk", "uk") and h.api.saved(ALLOWED) == ("ru", "ru")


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
