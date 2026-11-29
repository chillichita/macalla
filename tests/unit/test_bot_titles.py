"""The title shown for a video on cards, lists, batch results and the delete preview, and the unclear speech note."""

import pytest
from bot_support import make_video

from unit.test_bot_card import assert_valid_html, card
from unit.test_bot_ux import lr
from unit.test_bot_ux_a_base import lines, patch_settings, plain, video
from unit.test_bot_ux_b_base import B
from unit.test_bot_ux_b_nav import BatchApi, run_batch

AI = "Борщ по-домашнему"
UNCLEAR = "Речь распознана плохо, резюме по описанию"
UNCLEAR_EMPTY = "Речь распознана плохо, а описания нет: резюме не из чего составить"
NO_SPEECH = "Речи в видео нет"


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def titled(i=4, **over) -> dict:
    """A video without tags, so that a hashtag in a text can only come from a title."""
    return video(i, **{"title": None, "ai_title": None, "author": "Anna", "ai_tags": [], "user_tags": [], **over})


def shown_title(lang="ru", **over):
    from app.bot.messages import display_title

    return display_title(lang, titled(**over))


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Борщ", "Борщ"),
        ("Борщ #рецепт #суп", "Борщ"),
        ("#рецепт Борщ", "Борщ"),
        ("Борщ #борщ_по_домашнему #рецепт2", "Борщ"),
        ("2024 #итоги", "2024"),
    ],
)
def test_display_title_original_title_is_shown_without_hashtags(title, expected):
    assert shown_title(title=title, ai_title=AI) == expected


def test_display_title_hashtag_in_the_middle_leaves_the_other_words():
    assert shown_title(title="Рецепт #борщ на ужин").split() == ["Рецепт", "на", "ужин"]


@pytest.mark.parametrize(
    "title", [None, "", "   ", "#суп", "#суп #борщ", "#суп#борщ", "#суп 🔥🔥", "!!! #суп", "... — ..."]
)
def test_display_title_without_a_letter_or_digit_left_uses_the_ai_title(title):
    assert shown_title(title=title, ai_title=AI) == AI


@pytest.mark.parametrize("ai_title", [None, ""])
@pytest.mark.parametrize("title", [None, "#суп"])
def test_display_title_without_any_title_names_the_author(title, ai_title):
    assert shown_title(title=title, ai_title=ai_title) == "Видео от Anna"


@pytest.mark.parametrize("author", [None, ""])
@pytest.mark.parametrize("title", [None, "#суп"])
def test_display_title_without_title_and_author_is_none(title, author):
    assert shown_title(title=title, author=author) is None


def test_display_title_of_a_video_without_the_ai_title_key_names_the_author():
    from app.bot.messages import display_title

    v = make_video(title=None, author="Anna")
    v.pop("ai_title", None)

    assert display_title("ru", v) == "Видео от Anna"


@pytest.mark.parametrize("lang", ["xx", None, ""])
def test_display_title_unknown_language_falls_back_to_russian(lang):
    assert shown_title(lang) == "Видео от Anna"


def test_card_title_is_bold_and_without_hashtags():
    text = card(titled(title="Борщ #суп"))

    assert "<b>Борщ</b>" in text and "#суп" not in plain(text)


def test_card_without_own_title_shows_the_ai_title():
    text = card(titled(title="#суп", ai_title=AI))

    assert f"<b>{AI}</b>" in text and "#суп" not in plain(text)


@pytest.mark.parametrize("status,error", [("done", None), ("error", "llm_error")])
def test_card_without_any_title_names_the_author(status, error):
    text = card(titled(status=status, error_reason=error))

    assert "Видео от Anna" in plain(text)


def test_card_without_title_and_author_has_no_title():
    text = plain(card(titled(author=None)))

    assert "Видео от" not in text and "None" not in text and "#4" in text


def test_card_ai_title_is_escaped_exactly_once():
    text = card(titled(ai_title="<b>Tom & Jerry"))

    assert "&lt;b&gt;Tom &amp; Jerry" in text and "&amp;amp;" not in text
    assert_valid_html(text)


def test_card_shows_a_summary_of_2000_chars_whole_beside_a_long_note():
    from app.shared.schemas import NOTE_MAX

    head = "По речи: о борще."
    summary = "\n".join([head, *["• " + "п" * 200] * 7])
    summary += "\n• " + "к" * (2000 - len(summary) - 3)

    text = card(titled(title="Борщ", ai_summary=summary, user_note="з" * NOTE_MAX))

    assert len(summary) == 2000
    assert summary in plain(text) and len(text) <= 4096


def test_card_unclear_speech_with_summary_says_the_summary_is_by_description():
    text = plain(card(titled(error_reason="unclear_speech", ai_summary="По описанию: о борще.")))

    assert UNCLEAR in text and "По описанию: о борще." in text
    assert NO_SPEECH not in text and "а описания нет" not in text


def test_card_unclear_speech_without_summary_says_there_is_nothing_to_summarize():
    text = plain(card(titled(error_reason="unclear_speech", ai_summary=None)))

    assert UNCLEAR_EMPTY in text
    assert "резюме по описанию" not in text and NO_SPEECH not in text and "None" not in text


def test_card_clear_speech_has_no_unclear_speech_note():
    assert "распознана плохо" not in plain(card(titled(error_reason=None)))


def test_card_unclear_speech_is_a_done_card_without_retry():
    from app.bot.ui import card_kb

    v = titled(error_reason="unclear_speech")

    labels = [b.text for row in card_kb(v).inline_keyboard for b in row]
    assert UNCLEAR in plain(card(v))
    assert "❗" not in card(v) and "Повторить" not in labels


CASES = [
    ({"title": "Борщ #суп"}, "Борщ"),
    ({"title": "#суп", "ai_title": AI}, AI),
    ({}, "Видео от Anna"),
    ({"author": None}, "без названия"),
]
CASE_IDS = ["own", "ai", "author", "none"]


@pytest.mark.parametrize("over,expected", CASES, ids=CASE_IDS)
def test_archive_line_of_a_done_video_follows_the_title_rule(over, expected):
    w = B(titled(**over))

    m = w.show("archive")

    assert f"#4 {expected}" in lines(w.chat.msgs[m.id].text)


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_archive_line_of_an_unfinished_video_follows_the_title_rule(status):
    w = B(titled(status=status, ai_title=AI))

    m = w.show("archive")

    assert f"#4 ⏳ {AI}" in lines(w.chat.msgs[m.id].text)


@pytest.mark.parametrize("over,expected", CASES[:3], ids=CASE_IDS[:3])
def test_archive_line_of_a_failed_video_adds_the_shown_title_after_the_reason(over, expected):
    w = B(titled(status="error", error_reason="llm_error", **over))

    m = w.show("errors")

    assert f"#4 ❗ не удалось составить резюме · {expected}" in lines(w.chat.msgs[m.id].text)


def test_archive_line_of_a_failed_video_without_title_and_author_has_only_the_reason():
    w = B(titled(status="error", error_reason="llm_error", author=None))

    m = w.show("errors")

    assert "#4 ❗ не удалось составить резюме" in lines(w.chat.msgs[m.id].text)


def test_search_result_line_drops_the_hashtags_of_the_title():
    w = B(titled(title="Борщ #суп"))

    m = w.show("search", "борщ")

    assert "#4 Борщ" in lines(w.chat.msgs[m.id].text)


@pytest.mark.parametrize("over,expected", CASES, ids=CASE_IDS)
def test_batch_summary_line_follows_the_title_rule(over, expected):
    api = BatchApi([lr(4)], titled(**over))

    bot = run_batch(api)

    assert f"#4 {expected}" in lines(bot.edits[-1]["text"])


@pytest.mark.parametrize("over,expected", CASES[:3], ids=CASE_IDS[:3])
def test_delete_preview_without_summary_follows_the_title_rule(over, expected):
    from app.bot.ui import delete_text

    text = delete_text(titled(ai_summary=None, **over))

    assert expected in lines(text) and "#суп" not in plain(text)
