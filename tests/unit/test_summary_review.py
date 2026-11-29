"""Odd model answers, the yt-dlp placeholder title, the prompt limits and previews without the source label."""

import pytest

from unit import test_worker_pipeline as wp
from unit.test_bot_titles import AI, shown_title, titled
from unit.test_bot_ux_a_base import lines, patch_settings, plain
from unit.test_bot_ux_b_base import B
from unit.test_summary_format import MISSING, answer, run

env = wp.env


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def bullets(summary: str) -> list[str]:
    return summary.split("\n")[1:]


@pytest.mark.parametrize("title", ["TikTok video #7129000000000000000", "  TikTok video #1  "])
def test_display_title_placeholder_of_a_video_without_description_is_not_a_title(title):
    assert shown_title(title=title, ai_title=AI) == AI
    assert shown_title(title=title) == "Видео от Anna"


@pytest.mark.parametrize("title", ["TikTok video of my cat", "My TikTok video #1", "TikTok video #abc борщ"])
def test_display_title_similar_to_the_placeholder_is_kept(title):
    assert shown_title(title=title, ai_title=AI).startswith(title.split(" #")[0])


def test_display_title_drops_hashtags_of_the_model_title():
    assert shown_title(ai_title="Борщ #суп") == "Борщ"
    assert shown_title(ai_title="#борщ") == "Видео от Anna"


@pytest.mark.parametrize(
    "points",
    ['["Первый", "Второй"]', '[\n "Первый",\n "Второй"\n]', '  ["Первый","Второй"]  '],
    ids=["one_line", "multi_line", "padded"],
)
def test_points_sent_as_a_json_list_string_become_bullets(env, points):
    assert bullets(run(env, points=points).summary) == ["• Первый", "• Второй"]


def test_points_sent_as_an_empty_json_list_string_make_no_bullets(env):
    assert bullets(run(env, points="[]").summary) == []


def test_points_string_that_only_starts_like_a_list_is_split_by_lines(env):
    assert bullets(run(env, points="[важно] Первый\nВторой").summary) == ["• [важно] Первый", "• Второй"]


def test_points_items_that_are_not_text_are_dropped(env):
    r = run(env, points=[None, {"text": "a"}, 5, "Первый", ["б"]])

    assert bullets(r.summary) == ["• Первый"]


@pytest.mark.parametrize("points", [5, {}, True, None], ids=["number", "dict", "bool", "null"])
def test_points_of_a_wrong_type_make_no_bullets_instead_of_failing(env, points):
    assert bullets(run(env, points=points).summary) == []


@pytest.mark.parametrize("sent", ["• Свёклу", "•Свёклу", "- Свёклу", "* Свёклу", "1. Свёклу", "2) Свёклу"])
def test_a_marker_sent_with_a_point_is_not_doubled(env, sent):
    assert bullets(run(env, points=[sent]).summary) == ["• Свёклу"]


@pytest.mark.parametrize("sent", ["-5 градусов в морозилке", "1.5 стакана воды", "2024 год"])
def test_a_point_that_starts_with_a_number_or_a_minus_is_kept(env, sent):
    assert bullets(run(env, points=[sent]).summary) == [f"• {sent}"]


@pytest.mark.parametrize("sent,unclear", [("false", False), ("False", False), ("true", True), ("True", True), (None, False)])
def test_speech_unclear_sent_as_text_is_read_by_its_meaning(env, sent, unclear):
    assert run(env, speech_unclear=sent).speech_unclear is unclear


def test_unknown_source_counts_as_both(env):
    assert run(env, source="music", points=[]).summary.startswith("По речи и описанию: ")


def test_title_of_a_wrong_type_gives_no_ai_title(env):
    assert run(env, title=7).ai_title is None


def test_system_prompt_gives_the_limits_and_ties_the_title_to_metadata_when_speech_is_unclear(env):
    env.llm_content = [answer(points=MISSING)]
    env.run()

    prompt = wp.system_prompt(env.llm_calls[0])

    assert "до 300 символов" in prompt and "до 200 символов" in prompt and "до 60 символов" in prompt
    assert "summary и title только по метаданным" in prompt


SUMMARY = "По речи и описанию: Как сварить борщ.\n• Свёклу запечь"


def test_archive_line_shows_the_summary_without_its_source_label():
    w = B(titled(ai_summary=SUMMARY))

    m = w.show("archive")

    shown = lines(w.chat.msgs[m.id].text)
    assert any(line.startswith("Как сварить борщ.") for line in shown) and "По речи" not in w.text(m.id)


def test_delete_preview_shows_the_summary_without_its_source_label():
    from app.bot.ui import delete_text

    text = plain(delete_text(titled(ai_summary=SUMMARY)))

    assert "Как сварить борщ." in text and "По речи" not in text


def test_card_keeps_the_source_label():
    from app.bot.messages import card_text

    assert "По речи и описанию: Как сварить борщ." in plain(card_text("ru", titled(ai_summary=SUMMARY)))
