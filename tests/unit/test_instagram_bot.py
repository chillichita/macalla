"""Instagram in the bot: link intake, the platform button, the photo-post error and the texts."""

import pytest
from aiohttp import web
from bot_support import ALLOWED, make_video

from unit.test_bot_api_client import _run
from unit.test_bot_handlers import link_result, make_api, make_message, run_text

REEL = "https://www.instagram.com/reel/DAbc_12-xY9/"
LANGS = ("ru", "uk", "en")


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    from app.bot.messages import use_lang
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])
    monkeypatch.setattr(settings, "bot_batch_threshold", 100)
    monkeypatch.setattr(settings, "bot_edit_interval", 0)
    use_lang("ru")


def text_of(lang, key):
    from app.bot.messages import MESSAGES

    return MESSAGES[lang][key]


@pytest.mark.parametrize("text,url", [
    (REEL, REEL),
    ("instagram.com/p/DAbc_12-xY9/", "https://instagram.com/p/DAbc_12-xY9/"),
    ("https://instagr.am/p/DAbc_12-xY9/", "https://instagr.am/p/DAbc_12-xY9/"),
])
def test_on_text_instagram_link_is_sent_to_the_api(text, url):
    api = make_api([link_result(5)])

    run_text(make_message(text), api)

    assert [c.args for c in api.post_link.await_args_list] == [(ALLOWED, url)]


@pytest.mark.parametrize("url", [REEL, "https://instagr.am/p/DAbc_12-xY9/"])
def test_is_unsupported_instagram_link_is_false(url):
    from app.bot.links import is_unsupported

    assert is_unsupported(url) is False


def test_post_link_sends_only_the_url():
    seen = {}

    async def handler(request):
        seen["body"] = await request.json()
        return web.json_response({"id": 9, "status": "pending", "duplicate": False}, status=201)

    _run(handler, lambda c: c.post_link(777, REEL))

    assert seen == {"body": {"url": REEL}}


def buttons(video):
    from app.bot.ui import card_kb

    return [b for row in card_kb(video).inline_keyboard for b in row]


@pytest.mark.parametrize("status", ["done", "error", "processing"])
def test_card_kb_instagram_video_has_instagram_button_with_its_url(status):
    found = {b.text: b.url for b in buttons(make_video(status=status, source="instagram", url=REEL))}

    assert found["В Instagram ↗"] == REEL
    assert "В TikTok ↗" not in found


@pytest.mark.parametrize("over", [{"source": "tiktok"}, {}], ids=["tiktok", "no_source_field"])
def test_card_kb_tiktok_video_keeps_tiktok_button(over):
    labels = [b.text for b in buttons(make_video(**over))]

    assert "В TikTok ↗" in labels and "В Instagram ↗" not in labels


def test_card_kb_photo_unsupported_has_no_retry_button():
    video = make_video(status="error", error_reason="photo_unsupported", source="instagram", url=REEL)

    labels = [b.text for b in buttons(video)]

    assert "Повторить" not in labels
    assert "Удалить" in labels and "В Instagram ↗" in labels


def test_error_line_photo_unsupported_has_the_agreed_text_without_advice():
    from app.bot.messages import error_line

    video = make_video(status="error", error_reason="photo_unsupported", retry_count=0)

    assert error_line("ru", video) == "❗ Посты с фото пока не поддерживаются."


@pytest.mark.parametrize("lang", LANGS)
def test_short_reason_photo_unsupported_has_its_own_text(lang):
    from app.bot.messages import short_reason

    reason = short_reason(lang, make_video(status="error", error_reason="photo_unsupported"))

    assert reason == text_of(lang, "card_err_photo_unsupported")
    assert reason != text_of(lang, "card_err_unknown")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("key", ["start", "input_placeholder", "greeting_reply", "media_hint"])
def test_texts_that_name_platforms_name_both(lang, key):
    value = text_of(lang, key)

    assert "TikTok" in value and "Instagram" in value


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("key", [
    "index_empty", "results_empty_archive", "ask_empty_archive", "batch_not_tiktok", "err_bad_link",
    "card_advice_download_failed",
])
def test_neutral_texts_do_not_name_a_platform(lang, key):
    value = text_of(lang, key)

    assert "TikTok" not in value and "Instagram" not in value


@pytest.mark.parametrize("key,expected", [
    ("input_placeholder", "Ссылка TikTok, Instagram или слово для поиска"),
    ("batch_not_tiktok", "Не ссылки на видео: {n}"),
    ("card_advice_download_failed", "Проверьте, открывается ли видео, и нажмите «Повторить»."),
    ("btn_instagram", "В Instagram ↗"),
])
def test_texts_ru_have_the_agreed_wording(key, expected):
    assert text_of("ru", key) == expected


@pytest.mark.parametrize("key", ["btn_instagram", "card_fail_photo_unsupported", "card_err_photo_unsupported"])
def test_new_text_keys_exist_in_every_language(key):
    assert all(text_of(lang, key).strip() for lang in LANGS)
