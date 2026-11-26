"""Step 1.5-A: app.bot.links (A5, A7 classification, A6 constant)."""
from types import SimpleNamespace

import pytest


def test_max_links_is_10():
    from app.bot.links import MAX_LINKS

    assert MAX_LINKS == 10


def test_extract_links_plain_url_is_returned():
    from app.bot.links import extract_links

    assert extract_links("https://www.tiktok.com/@u/video/1") == ["https://www.tiktok.com/@u/video/1"]


def test_extract_links_surrounding_text_and_trailing_punctuation_stripped():
    from app.bot.links import extract_links

    assert extract_links("смотри https://vm.tiktok.com/abc/, класс!") == ["https://vm.tiktok.com/abc/"]


@pytest.mark.parametrize("tail", [".", ",", ";", ":", "!", "?", ")", ">", "]", "»", '"', "'"])
def test_extract_links_each_trailing_char_is_stripped(tail):
    from app.bot.links import extract_links

    assert extract_links(f"x https://vm.tiktok.com/abc{tail} y") == ["https://vm.tiktok.com/abc"]


def test_extract_links_duplicates_removed_keeping_order():
    from app.bot.links import extract_links

    text = "https://vm.tiktok.com/b https://vm.tiktok.com/a https://vm.tiktok.com/b"
    assert extract_links(text) == ["https://vm.tiktok.com/b", "https://vm.tiktok.com/a"]


def test_extract_links_text_link_entity_url_is_included():
    from app.bot.links import extract_links

    ent = SimpleNamespace(type="text_link", url="https://vm.tiktok.com/hidden", offset=0, length=4)
    assert extract_links("наше видео", [ent]) == ["https://vm.tiktok.com/hidden"]


def test_extract_links_non_text_link_entity_is_ignored():
    from app.bot.links import extract_links

    ent = SimpleNamespace(type="bold", url=None, offset=0, length=4)
    assert extract_links("просто текст", [ent]) == []


def test_extract_links_entity_duplicate_of_text_url_is_sent_once():
    from app.bot.links import extract_links

    ent = SimpleNamespace(type="text_link", url="https://vm.tiktok.com/a", offset=0, length=4)
    assert extract_links("link https://vm.tiktok.com/a", [ent]) == ["https://vm.tiktok.com/a"]


@pytest.mark.parametrize("text", ["", "нет ссылок", "ftp://x.com/a"])
def test_extract_links_no_http_links_returns_empty(text):
    from app.bot.links import extract_links

    assert extract_links(text) == []


def test_extract_links_entities_none_is_accepted():
    from app.bot.links import extract_links

    assert extract_links("https://vm.tiktok.com/a", None) == ["https://vm.tiktok.com/a"]


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/watch?v=abc",
        "https://www.youtube.com/watch?v=abc",
        "https://m.youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://www.instagram.com/reel/abc/",
        "https://instagram.com/p/abc",
        "https://instagr.am/p/abc",
        "https://YouTube.com/watch?v=abc",
    ],
)
def test_is_unsupported_youtube_instagram_hosts_true(url):
    from app.bot.links import is_unsupported

    assert is_unsupported(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://notyoutube.com/",
        "https://youtube.com.evil.com/",
        "https://evil.com/youtube.com",
        "https://vm.tiktok.com/abc",
        "https://www.tiktok.com/@u/video/1",
        "https://xinstagram.com/",
    ],
)
def test_is_unsupported_other_hosts_false(url):
    from app.bot.links import is_unsupported

    assert is_unsupported(url) is False


def test_unsupported_hosts_constant_matches_plan():
    from app.bot.links import UNSUPPORTED_HOSTS

    assert set(UNSUPPORTED_HOSTS) == {"youtube.com", "youtu.be", "instagram.com", "instagr.am"}


# --- bare links, TikTok Lite promo, captions ---------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("vm.tiktok.com/ZMabc/", ["https://vm.tiktok.com/ZMabc/"]),
    ("смотри www.tiktok.com/@a/video/1, круто", ["https://www.tiktok.com/@a/video/1"]),
    ("youtu.be/abc", ["https://youtu.be/abc"]),
    ("https://www.tiktok.com/@a/video/1", ["https://www.tiktok.com/@a/video/1"]),  # not found twice
    ("зайди на tiktok.com или user@tiktok.com/x", []),  # a bare host without a path, an address
])
def test_bare_links(text, expected):
    from app.bot.links import extract_links

    assert extract_links(text) == expected


def test_tiktok_lite_promo_link_is_dropped():
    from app.bot.links import extract_links

    text = "https://vm.tiktok.com/ZMabc/ Поделились через TikTok Lite https://www.tiktok.com/tiktoklite?x=1"

    assert extract_links(text) == ["https://vm.tiktok.com/ZMabc/"]
