"""Every kind of answer follows the interface language of the user."""

import pytest
from aiogram.types import Dice
from bot_support import ALLOWED, api_error

from unit.test_bot_ask_base import reply
from unit.test_bot_lang_base import (
    UK_BUTTON,
    in_lang,
    label,
    lang_harness,
    old_button,
    plural_of,
    press,
    russian_left,
    said,
    say,
    send,
    table,
    tap,
    tr,
    visible,
)
from unit.test_bot_ux_a_base import TT, VID, lines, link, video
from unit.test_bot_voice_base import voice

UK = ("uk", "uk")
QUESTION = "что приготовить"


@pytest.fixture
def h(monkeypatch):
    with lang_harness(monkeypatch, video(VID, original_language="en"), saved=UK) as running:
        yield running


def one(h, text: str):
    """Say text and return the one message it brought."""
    new = say(h, text)
    assert len(new) == 1, [m.sent for m in new]
    return new[0]


def card_lines(lang: str, v: dict) -> list[str]:
    from app.bot.messages import card_text

    return in_lang(lang, lambda: lines(card_text(lang, v)))


def open_card(h) -> int:
    """Find the video by a word and open its card in the results message."""
    m = one(h, "борщ")
    tap(h, m.id, f"#{VID}")
    return m.id


def test_start_in_ukrainian_greets_with_the_ukrainian_bottom_keyboard(h):
    from app.bot.links import MAX_LINKS
    from app.bot.messages import Raw

    m = one(h, "/start")

    meta = Raw(tr("uk", "home_meta", n=1))
    assert lines(m.sent) == said("uk", "start", max=MAX_LINKS, meta=meta)
    assert [[b.text for b in row] for row in m.markup.keyboard] == [
        [table("uk")["btn_archive"], table("uk")["btn_by_tags"]]]
    assert m.markup.input_field_placeholder == table("uk")["input_placeholder"]


def test_link_intake_in_ukrainian_accepts_the_link_in_ukrainian(h):
    h.api.links = [link(9)]

    m = one(h, TT + "abc")

    assert h.lines(m.id) == said("uk", "accepted", id=9)
    assert russian_left(visible(h, [m])) == []


def test_unknown_command_is_refused_in_ukrainian(h):
    m = one(h, "/nothing")

    assert lines(m.sent) == said("uk", "unknown_command")


def test_search_results_are_in_ukrainian(h):
    m = one(h, "борщ")

    assert h.lines(m.id)[0] == said("uk", "results_head_q", q="борщ", total=1)[0]
    assert russian_left(visible(h, [m])) == []


def test_search_without_results_is_answered_in_ukrainian(h):
    h.api.hits["уха"] = []

    m = one(h, "уха")

    assert h.lines(m.id) == said("uk", "results_none")
    assert h.labels(m.id) == [label("uk", "btn_ask")]


@pytest.mark.parametrize("minutes,seconds", [(1, 60), (2, 120), (5, 300)])
def test_note_prompt_in_ukrainian_uses_the_ukrainian_plural_of_minutes(h, monkeypatch, minutes, seconds):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_note_timeout", seconds)

    m = one(h, f"/note {VID}")

    word = plural_of("uk", minutes, "plural_minute")
    assert lines(m.sent) == said("uk", "note_ask", id=VID) + said("uk", "mode_wait", n=minutes, word=word)
    assert h.labels(m.id) == [label("uk", "btn_cancel")]


def test_note_timer_closes_the_prompt_in_the_language_of_the_user(h, monkeypatch):
    from app.config import settings

    # So short a timer runs out at once in this harness.
    monkeypatch.setattr(settings, "bot_note_timeout", 1)

    m = one(h, f"/note {VID}")

    assert h.lines(m.id) == said("uk", "note_timeout", id=VID)


def test_note_saved_in_ukrainian(h):
    say(h, f"/note {VID}")

    say(h, "моя заметка")

    assert h.holding(said("uk", "note_saved", id=VID)[0])


def test_media_hint_is_in_ukrainian(h):
    (m,) = send(h, dice=Dice(emoji="🎲", value=1))

    assert lines(m.sent) == said("uk", "media_hint")


def test_tag_screen_is_in_ukrainian(h):
    h.api.extra["tags"] = [{"name": "суп", "count": 4}]

    m = one(h, "/tags")

    assert h.lines(m.id) == said("uk", "index_head", total=1) + said("uk", "results_shown", a=1, b=1, total=1)


def test_card_opened_from_the_results_is_in_ukrainian_with_the_original_language(h):
    shown = open_card(h)

    assert h.lines(shown) == card_lines("uk", h.api.videos[VID])
    assert label("uk", "btn_delete") in h.labels(shown) and label("uk", "btn_note") in h.labels(shown)
    assert russian_left(h.lines(shown) + h.labels(shown)) == []


def test_delete_preview_and_its_toast_are_in_ukrainian(h):
    from app.bot.messages import Raw

    shown = open_card(h)

    tap(h, shown, label("uk", "btn_delete"))
    preview = h.lines(shown)
    offered = h.labels(shown)
    result = tap(h, shown, label("uk", "btn_delete"))

    note = Raw(tr("uk", "note_no"))
    assert preview == said("uk", "delete_preview", id=VID, preview="Summary", tags=2, note=note)
    assert offered == [label("uk", "btn_cancel"), label("uk", "btn_delete")]
    assert result.toast == label("uk", "toast_deleted", id=VID)


def test_button_failure_toast_is_in_ukrainian(h):
    shown = open_card(h)
    tap(h, shown, label("uk", "btn_delete"))
    h.api.errors["delete_video"] = api_error("internal_error", 500)

    result = tap(h, shown, label("uk", "btn_delete"))

    assert result.toast == label("uk", "err_retry")


def test_ask_waits_and_answers_in_the_interface_language(h):
    m = one(h, f"/ask {QUESTION}")

    assert lines(m.sent) == said("uk", "ask_waiting")
    assert h.lines(m.id)[0] == said("uk", "ask_question", q=QUESTION)[0]


def test_ask_without_an_answer_says_so_in_ukrainian(h):
    h.api.replies = [reply(found=False)]
    h.api.hits[QUESTION] = []

    m = one(h, f"/ask {QUESTION}")

    assert h.lines(m.id) == said("uk", "ask_not_found_empty")


def test_ask_daily_limit_is_explained_with_ukrainian_plurals(h):
    h.api.errors["ask"] = api_error("daily_limit", 429, 12000)

    m = one(h, f"/ask {QUESTION}")

    wait = f"{tr('uk', 'wait_hours', n=3)} {tr('uk', 'wait_minutes', n=20)}"
    word = plural_of("uk", 50, "plural_question")
    assert h.lines(m.id) == said("uk", "ask_daily", limit=50, word=word, wait=wait)


def test_voice_choice_is_offered_in_ukrainian(h):
    h.api.hears("борщ со свёклой")

    (m,) = send(h, voice=voice())

    assert lines(m.sent) == said("uk", "voice_working")
    expected = said("uk", "voice_recognized", text="борщ со свёклой") + said("uk", "voice_what")
    assert h.lines(m.id) == expected
    assert h.rows(m.id) == [[label("uk", "btn_ask"), label("uk", "btn_find")], [label("uk", "btn_cancel")]]


def test_voice_hour_limit_is_explained_in_ukrainian(h):
    h.api.errors["post_voice"] = api_error("voice_limit", 429, 900)

    (m,) = send(h, voice=voice())

    wait = tr("uk", "wait_minutes", n=15)
    assert h.lines(m.id) == said("uk", "voice_limit", limit=20, wait=wait)


@pytest.mark.parametrize("n", [4, 5])
def test_batch_progress_and_summary_use_the_saved_language_and_its_plural(monkeypatch, n):
    from app.bot import ui

    ids = list(range(1, n + 1))
    videos = [video(1, title=None, ai_title=None, author=None), *[video(i) for i in ids[1:]]]
    with lang_harness(monkeypatch, *videos, saved=UK) as h:
        h.api.links = [link(i) for i in ids]

        (m,) = say(h, " ".join(f"{TT}x{i}" for i in ids), code="ru")

        word = plural_of("uk", n, "plural_link")
        progress = tr("uk", "batch_progress", k=0, n=n, word=word, bar=ui.progress_bar(0, n))
        assert m.sent == progress
        assert h.lines(m.id)[0] == said("uk", "batch_done", ok=n, n=n)[0]
        untitled = tr("uk", "batch_line_ok", id=1, title=tr("uk", "untitled"))
        assert lines(untitled)[0] in h.lines(m.id)


def test_button_of_an_old_russian_card_works_in_the_new_language(monkeypatch):
    with lang_harness(monkeypatch, video(VID), saved=("ru", "ru")) as h:
        shown = open_card(h)
        (screen,) = say(h, "/language")
        tap(h, screen.id, UK_BUTTON)

        tap(h, shown, "Удалить")

        assert h.lines(shown)[0] == said("uk", "delete_preview", id=VID, preview="", tags=0, note="")[0]
        assert h.labels(shown) == [label("uk", "btn_cancel"), label("uk", "btn_delete")]


def test_old_search_cancel_button_answers_in_ukrainian(h):
    shown = old_button(h, "n:cx:0:2", "Отмена")

    press(h, shown, "n:cx:0:2")

    assert h.lines(shown) == said("uk", "search_cancel")


def test_old_voice_button_is_called_out_of_date_in_ukrainian(h):
    shown = old_button(h, "n:va:0:0", "Спросить архив")

    result = press(h, shown, "n:va:0:0")

    assert result.toast == label("uk", "toast_stale_voice")
    assert h.api.asked == [] and {c[1] for c in h.api.calls} <= {ALLOWED}
