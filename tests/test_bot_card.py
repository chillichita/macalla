"""Step 1.5-B: result card text and the Raw marker in app.bot.messages (B9, K1-K5). Pure functions, no I/O."""
import re

import pytest

from bot_support import make_video

ALLOWED_TAGS = re.compile(r"</?(b|i|code)>")
HOSTILE = "<b>x</b> & <script>alert(1)</script>"


def card(video, lang="ru"):
    from app.bot.messages import card_text

    return card_text(lang, video)


def assert_valid_html(text):
    stripped = ALLOWED_TAGS.sub("", text)
    assert "<" not in stripped
    assert "&amp;amp;" not in text
    assert "&" not in re.sub(r"&(amp|lt|gt);", "", text), "dangling or unescaped ampersand"


# --- K1: done -----------------------------------------------------------------------------------


def test_card_done_contains_id_title_author_duration_summary_tags_note_and_url():
    v = make_video(
        42, title="My Title", author="Some Author", duration_sec=125, ai_summary="Short summary here",
        ai_tags=["cats", "pets"], user_tags=["mine"], user_note="remember me", url="https://www.tiktok.com/@a/video/42",
    )

    text = card(v)

    assert text.startswith("✅")
    for part in ("#42", "My Title", "Some Author", "2:05", "Short summary here", "cats, pets, mine", "remember me", "https://www.tiktok.com/@a/video/42"):
        assert part in text


def test_card_done_title_is_bold():
    assert "<b>My Title</b>" in card(make_video(title="My Title"))


def test_card_done_no_speech_says_there_is_no_speech():
    text = card(make_video(status="done", error_reason="no_speech"))

    assert "Речи в видео нет" in text


# --- B9: error ----------------------------------------------------------------------------------


def test_card_error_starts_with_cross_and_has_id():
    text = card(make_video(7, status="error", error_reason="download_failed"))

    assert text.startswith("❌") and "#7" in text


def test_card_error_text_depends_on_reason_code():
    cards = {c: card(make_video(7, status="error", error_reason=c)) for c in ("download_failed", "transcribe_timeout", "llm_error")}
    generic = card(make_video(7, status="error", error_reason="something_unknown"))

    assert len(set(cards.values())) == 3
    assert all(c != generic for c in cards.values())


@pytest.mark.parametrize(
    "reason", ["download_failed", "transcribe_timeout", "llm_error", "queue_unavailable", "internal_error", "weird_code", "", None]
)
def test_card_error_never_contains_raw_reason_and_has_retry_hint(reason):
    text = card(make_video(7, status="error", error_reason=reason))

    assert text.startswith("❌")
    if reason:
        assert reason not in text
    assert "/retry 7" in text  # step 1.5-C: inverted from "no /retry"


def test_card_error_hostile_reason_value_does_not_leak():
    text = card(make_video(7, status="error", error_reason="<b>/tmp/x</b>"))

    assert "/tmp/x" not in text and "&lt;b&gt;" not in text
    assert_valid_html(text)


# --- K2: escaping -------------------------------------------------------------------------------


def test_card_hostile_values_are_escaped_once_everywhere():
    v = make_video(
        title=HOSTILE, author=HOSTILE, ai_summary=HOSTILE, ai_tags=[HOSTILE], user_tags=["<i>t</i> & co"], user_note=HOSTILE,
        url="https://www.tiktok.com/@a/video/1?x=1&y=2",
    )

    text = card(v)

    assert_valid_html(text)
    assert "&lt;script&gt;" in text and "&amp;" in text
    assert "<script>" not in text


def test_card_ampersand_in_title_is_escaped_exactly_once():
    text = card(make_video(title="Tom & Jerry"))

    assert "Tom &amp; Jerry" in text and "&amp;amp;" not in text


# --- K3: length ---------------------------------------------------------------------------------


@pytest.mark.parametrize("unit", ["&", "<", "&<"])
def test_card_huge_summary_fits_telegram_limit_without_broken_entities(unit):
    text = card(make_video(ai_summary=unit * 10000))

    assert len(text) <= 4096
    assert_valid_html(text)


def test_card_all_fields_huge_fits_telegram_limit():
    big = "&<" * 10000
    text = card(make_video(title=big, author=big, ai_summary=big, ai_tags=[big] * 30, user_tags=[big] * 30, user_note=big))

    assert len(text) <= 4096
    assert_valid_html(text)


# --- K4: missing fields -------------------------------------------------------------------------


def test_card_missing_fields_has_no_none_text_and_keeps_id():
    v = make_video(title=None, author=None, duration_sec=None, ai_summary=None, user_note=None, ai_tags=[], user_tags=[])

    text = card(v)

    assert "None" not in text
    assert "#1" in text


def test_card_error_with_missing_fields_has_no_none_text():
    text = card(make_video(status="error", error_reason=None, title=None, author=None, duration_sec=None, ai_summary=None))

    assert "None" not in text


def test_card_author_only_has_no_dangling_separator():
    text = card(make_video(author="Only Author", duration_sec=None))

    assert "Only Author" in text and "Only Author ·" not in text and "· Only Author" not in text


# --- K5: messages table, lang fallback, Raw -----------------------------------------------------


@pytest.mark.parametrize("lang", ["xx", None, ""])
def test_card_unknown_or_missing_language_falls_back_to_ru(lang):
    v = make_video(title="T")

    assert card(v, lang) == card(v, "ru")


@pytest.mark.parametrize("v", [make_video(), make_video(status="error", error_reason="llm_error"), make_video(error_reason="no_speech")])
def test_card_builds_for_every_state_without_missing_message_keys(v):
    assert card(v)  # a missing MESSAGES["ru"] key would raise KeyError


def test_raw_is_a_str_subclass():
    from app.bot.messages import Raw

    assert issubclass(Raw, str) and Raw("a") == "a"


def test_t_does_not_escape_raw_value_but_escapes_plain_str():
    from app.bot.messages import MESSAGES, Raw, t

    key = next(k for k, v in MESSAGES["ru"].items() if "{id}" in v)

    assert "<b>x</b>" in t("ru", key, id=Raw("<b>x</b>"))
    assert "&lt;b&gt;x&lt;/b&gt;" in t("ru", key, id="<b>x</b>")


def test_t_raw_built_from_esc_is_not_escaped_twice():
    from app.bot.messages import MESSAGES, Raw, esc, t

    key = next(k for k, v in MESSAGES["ru"].items() if "{id}" in v)

    out = t("ru", key, id=Raw(", ".join(esc(x) for x in ["a&b", "<c>"])))

    assert "a&amp;b, &lt;c&gt;" in out and "&amp;amp;" not in out
