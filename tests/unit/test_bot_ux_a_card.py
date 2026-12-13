"""Video card: buttons per status, error texts, the video text view, delete and retry presses."""

import html
import re

import pytest
from aiogram.types import BufferedInputFile
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    VID,
    World,
    lines,
    patch_settings,
    plain,
    rows,
    video,
)

DONE_ROWS = [["Текст видео", "В TikTok ↗"], ["Теги (2)", "Заметка"], ["Поделиться", "Удалить"]]
ERROR_ROWS = [["Повторить", "В TikTok ↗"], ["Поделиться", "Удалить"]]
NO_RETRY_ROWS = [["В TikTok ↗"], ["Поделиться", "Удалить"]]
EXHAUSTED = "Попытки закончились. Удалите видео и пришлите ссылку заново."

# Each value is (first sentence, the rest of the text shown while a retry is possible).
ERRORS = {
    "download_failed": ("Не удалось скачать видео: возможно, оно удалено или закрыто.", "Проверьте, открывается ли видео, и нажмите «Повторить»."),
    "audio_failed": ("Не удалось извлечь звук.", "Нажмите «Повторить»."),
    "transcribe_failed": ("Не удалось распознать речь.", "Нажмите «Повторить»."),
    "transcribe_timeout": ("Распознавание речи заняло слишком много времени.", "Нажмите «Повторить»."),
    "llm_error": ("Не удалось составить резюме.", "Нажмите «Повторить» через несколько минут."),
    "queue_unavailable": ("Обработка временно недоступна.", "Нажмите «Повторить» через пару минут."),
    "timeout": ("Обработка заняла слишком много времени.", "Нажмите «Повторить»."),
    "internal_error": ("Что-то пошло не так.", "Нажмите «Повторить»."),
    "something_unknown": ("Что-то пошло не так.", "Нажмите «Повторить»."),
}
FINAL_ERRORS = {
    "too_long": "❗ Видео длиннее 30 минут, такие я не обрабатываю. Его можно удалить.",
    "too_large": "❗ Файл видео слишком большой, такие я не обрабатываю. Его можно удалить.",
}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def card(**over) -> World:
    """Redraw message CARD as the card of one video."""
    w = World(video(**over))
    w.press("dn")
    return w


def failed(reason="download_failed", **over) -> World:
    return card(status="error", error_reason=reason, **over)


def test_card_done_buttons_are_text_and_tiktok_then_tags_and_note_then_delete():
    w = card(transcript="речь")

    assert w.rows() == DONE_ROWS


@pytest.mark.parametrize("transcript", [None, ""])
def test_card_done_without_transcript_has_no_text_button(transcript):
    w = card(transcript=transcript)

    assert w.rows() == [["В TikTok ↗"], ["Теги (2)", "Заметка"], ["Поделиться", "Удалить"]]


@pytest.mark.parametrize(
    "ai,user,label",
    [(["a", "b"], ["b", "c"], "Теги (3)"), ([], [], "Теги (0)"), (["a"], ["a"], "Теги (1)")],
)
def test_card_tags_button_counts_distinct_tags(ai, user, label):
    w = card(ai_tags=ai, user_tags=user)

    assert label in [x for row in w.rows() for x in row]


def test_card_tiktok_button_opens_the_video_url():
    w = card(url="https://www.tiktok.com/@a/video/777")

    assert w.button(CARD, "В TikTok ↗").url == "https://www.tiktok.com/@a/video/777"


def test_card_share_button_offers_telegram_and_copy_then_returns_to_the_card():
    url = "https://www.tiktok.com/@a/video/777"
    w = card(url=url, transcript="речь")

    w.press("sh")

    assert w.rows() == [["Отправить в Telegram"], ["Копировать ссылку"], ["◀ Назад"]]
    shared = "https://t.me/share/url?url=https%3A%2F%2Fwww.tiktok.com%2F%40a%2Fvideo%2F777"
    assert w.button(CARD, "Отправить в Telegram").url == shared
    assert w.button(CARD, "Копировать ссылку").copy_text.text == url

    w.press("nd")

    assert w.rows() == DONE_ROWS


def test_card_error_buttons_are_retry_and_tiktok_then_delete():
    w = failed()

    assert w.rows() == ERROR_ROWS


@pytest.mark.parametrize("over", [{"reason": "too_long"}, {"reason": "too_large"}, {"retry_count": 3}])
def test_card_error_without_possible_retry_has_no_retry_button(over):
    w = failed(**over)

    assert w.rows() == NO_RETRY_ROWS


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_card_unfinished_video_has_only_tiktok_and_share(status):
    w = card(status=status, transcript="речь")

    assert w.rows() == [["В TikTok ↗"], ["Поделиться"]]


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_card_unfinished_video_says_it_is_still_processing(status):
    w = card(status=status)

    assert "⏳ Ещё обрабатывается. Когда закончу, пришлю результат." in w.text()


def test_card_opened_from_results_keeps_the_back_row():
    w = World(video(transcript="речь"))

    w.press("op")

    assert w.rows() == [*DONE_ROWS, ["◀ К результатам"]]


def test_card_does_not_contain_the_transcript():
    w = card(transcript="секретная расшифровка речи")

    assert "секретная расшифровка речи" not in w.text()


def test_card_shows_first_five_distinct_hashtags_and_the_rest_as_a_count():
    w = card(ai_tags=["t1", "t2", "t3", "t4"], user_tags=["t2", "t5", "t6", "t7", "t8"])

    assert re.findall(r"#t\d", w.text()) == ["#t1", "#t2", "#t3", "#t4", "#t5"]
    assert "+3" in w.text()


def test_card_with_exactly_five_distinct_hashtags_has_no_counter():
    w = card(ai_tags=["t1", "t2", "t3"], user_tags=["t3", "t4", "t5"])

    assert len(re.findall(r"#t\d", w.text())) == 5 and "+" not in w.text()


def test_card_cuts_a_long_note_to_500_characters():
    w = card(user_note="я" * 600)

    assert "я" * 499 in w.text() and "я" * 501 not in w.text()


def test_card_escapes_the_user_note():
    w = card(user_note="<b>жир</b> & co")

    assert "&lt;b&gt;жир&lt;/b&gt; &amp; co" in w.chat.msgs[CARD].text


@pytest.mark.parametrize("reason", ERRORS)
def test_card_error_with_possible_retry_shows_the_text_of_its_code(reason):
    first, rest = ERRORS[reason]

    w = failed(reason)

    assert f"❗ {first} {rest}" in w.text()


@pytest.mark.parametrize("reason", ERRORS)
def test_card_error_with_exhausted_retries_replaces_the_advice(reason):
    first, rest = ERRORS[reason]

    w = failed(reason, retry_count=3)

    text = w.text()
    assert f"❗ {first}" in text and EXHAUSTED in text
    assert text.index(first) < text.index(EXHAUSTED)
    assert rest not in text and "«Повторить»" not in text


@pytest.mark.parametrize("retry_count", [0, 3])
@pytest.mark.parametrize("reason", FINAL_ERRORS)
def test_card_error_too_long_or_too_large_keeps_its_text_at_any_retry_count(reason, retry_count):
    w = failed(reason, retry_count=retry_count)

    assert FINAL_ERRORS[reason] in w.text() and "Попытки закончились" not in w.text()


def test_text_view_sends_a_new_message_with_header_and_escaped_transcript():
    w = card(transcript="<b>привет</b> & пока")

    result = w.tap(CARD, "Текст видео")

    (m,) = result.new
    assert lines(m.text)[0] == "Текст видео #4"
    assert "&lt;b&gt;привет&lt;/b&gt; &amp; пока" in m.text


def test_text_view_leaves_the_card_unchanged():
    w = card(transcript="речь")
    before = (w.chat.msgs[CARD].text, w.rows())

    w.tap(CARD, "Текст видео")

    assert (w.chat.msgs[CARD].text, w.rows()) == before


def test_text_view_just_under_the_telegram_limit_is_a_message_not_a_file():
    w = card(transcript="a" * 4000)

    result = w.press("tv")

    assert w.chat.docs == []
    assert "a" * 4000 in result.new[-1].text


@pytest.mark.parametrize("transcript", ["a" * 4097, "😀" * 2100], ids=["ascii", "utf16_pairs"])
def test_text_view_over_the_telegram_limit_sends_a_text_file(transcript):
    w = card(transcript=transcript)

    result = w.press("tv")

    ((document, caption),) = w.chat.docs
    assert isinstance(document, BufferedInputFile) and document.filename == "video-4.txt"
    assert transcript in document.data.decode("utf-8-sig")
    assert plain(caption) == "Текст видео #4"
    assert len(result.new) == 1


@pytest.mark.parametrize("transcript", [None, ""])
def test_text_view_old_button_without_transcript_gives_a_toast(transcript):
    w = card(transcript=transcript)

    result = w.press("tv")

    assert result.toast == "❗ У видео #4 нет текста"
    assert result.new == [] and w.chat.docs == []


def test_text_view_of_another_users_video_shows_nothing_of_it():
    w = World(video(transcript="чужая речь"))
    w.api.owner[VID] = OTHER

    result = w.press("tv")

    assert result.toast == "❗ Видео уже удалено"
    assert all("чужая речь" not in m.text for m in w.chat.msgs.values())
    assert w.api.names("get_video") == [("get_video", ALLOWED, VID)]


@pytest.mark.parametrize("code", ["mo", "ls"])
def test_old_more_and_less_buttons_redraw_the_card_text_and_buttons(code):
    w = World(video(transcript="речь"))

    w.press(code)

    assert "#4" in w.text() and "Борщ" in w.text()
    assert w.rows() == DONE_ROWS


@pytest.mark.parametrize("code", ["mo", "tg", "nt", "dl", "rt", "tv"])
def test_button_of_a_deleted_video_gives_a_toast_and_marks_the_message_deleted(code):
    w = World()

    result = w.press(code)

    assert result.toast == "❗ Видео уже удалено"
    assert w.text() == "🗑 Удалено #4" and w.rows() == [["Архив"]]


def test_delete_confirm_shows_the_deleted_text_in_message_and_toast():
    w = card()
    w.tap(CARD, "Удалить")

    result = w.tap(CARD, "Удалить")

    assert result.toast == "🗑 Удалено #4" and w.text() == "🗑 Удалено #4"
    assert w.api.names("delete_video") == [("delete_video", ALLOWED, VID)]


def test_delete_cancel_returns_the_card_without_deleting():
    w = card(transcript="речь")
    w.tap(CARD, "Удалить")

    result = w.tap(CARD, "Отмена")

    assert result.toast == "Удаление отменено" and w.rows() == DONE_ROWS
    assert w.api.names("delete_video") == []


def test_retry_press_toasts_and_turns_the_card_into_accepted():
    w = failed()

    result = w.tap(CARD, "Повторить")

    assert result.toast == "✅ Поставлено на повторную обработку"
    assert lines(w.chat.msgs[CARD].text) == ["Принято #4", "⏳ В очереди"]
    assert w.store.msgs[ALLOWED, VID] == (ALLOWED, CARD)
    assert w.api.names("retry_video") == [("retry_video", ALLOWED, VID)]


def test_retry_press_at_the_limit_toasts_and_redraws_the_whole_card():
    w = failed()
    stale = w.data(CARD, "Повторить")
    w.api.videos[VID]["retry_count"] = 3

    result = w.press(stale.a, stale.v, stale.i)

    assert result.toast == "❗ Лимит повторов исчерпан"
    assert EXHAUSTED in w.text() and w.rows() == NO_RETRY_ROWS


def test_retry_press_on_a_video_that_is_no_longer_failed_toasts_and_redraws_the_card():
    w = failed()
    w.api.videos[VID].update(status="done", error_reason=None, transcript="речь")

    result = w.press("rt")

    assert result.toast == "❗ Повторить можно только видео с ошибкой (#4)"
    assert w.rows() == DONE_ROWS and "Не удалось" not in w.text()


def test_retry_press_refused_by_the_api_limit_toasts_the_reason():
    w = failed()
    w.api.errors["retry_video"] = api_error("retry_limit", 409)

    result = w.press("rt")

    assert result.toast == "❗ Лимит повторов исчерпан"


def test_card_text_function_does_not_include_the_transcript():
    from app.bot.messages import card_text

    text = card_text("ru", video(transcript=html.escape("hello & bye")))

    assert "hello" not in text


def test_card_keyboard_rows_do_not_contain_expand_buttons():
    w = card(transcript="речь", user_note="n")

    labels = [x for row in rows(w.chat.msgs[CARD].markup) for x in row]

    assert "⋯" not in labels and "✕" not in labels
