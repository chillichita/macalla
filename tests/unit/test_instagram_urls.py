"""Instagram links: hosts, path forms, one hash per post, /share/ resolving, unchanged TikTok."""

import hashlib

import pytest

from app.api import urls
from app.api.errors import ApiError
from unit import test_api_urls as url_fakes

CODE = "DAbc_12-xY9"
REEL = f"https://www.instagram.com/reel/{CODE}/"
POST = f"https://www.instagram.com/p/{CODE}/"
HASH = hashlib.sha256(f"instagram:{CODE}".encode()).hexdigest()
SHARE = "https://www.instagram.com/share/reel/BAbcdef123"
LOGIN = "https://www.instagram.com/accounts/login/?next=%2Freel%2F"

opener = url_fakes.opener


def err(raw, resolve=url_fakes.no_network) -> ApiError:
    with pytest.raises(ApiError) as e:
        urls.validate_and_hash(raw, resolve=resolve)
    return e.value


@pytest.mark.parametrize("raw,stored", [
    (REEL, REEL),
    (f"https://www.instagram.com/reel/{CODE}", REEL),
    (f"https://www.instagram.com/reels/{CODE}/", REEL),
    (f"https://www.instagram.com/some.user_1/reel/{CODE}/", REEL),
    (f"http://instagram.com/reel/{CODE}/", REEL),
    (f"https://m.instagram.com/reel/{CODE}/", REEL),
    (f"https://instagr.am/reel/{CODE}/", REEL),
    (f"https://www.instagr.am/reel/{CODE}/", REEL),
    (f"https://WWW.Instagram.COM/reel/{CODE}/", REEL),
    (REEL + "?igsh=abc&utm_source=ig_web#frag", REEL),
    (POST, POST),
    (f"https://www.instagram.com/tv/{CODE}/", POST),
    (f"https://www.instagram.com/some.user_1/p/{CODE}/?img_index=3", POST),
])
def test_validate_and_hash_instagram_form_returns_normalized_url_hash_and_source(raw, stored):
    assert urls.validate_and_hash(raw, resolve=url_fakes.no_network) == (stored, HASH, "instagram")


def test_validate_and_hash_instagram_code_case_changes_the_hash():
    lower = urls.validate_and_hash("https://www.instagram.com/reel/abcdef/", resolve=url_fakes.no_network)
    upper = urls.validate_and_hash("https://www.instagram.com/reel/ABCDEF/", resolve=url_fakes.no_network)

    assert lower[1] != upper[1]
    assert upper[0] == "https://www.instagram.com/reel/ABCDEF/"


@pytest.mark.parametrize("length", [5, 64])
def test_validate_and_hash_instagram_code_at_length_limit_is_accepted(length):
    raw = f"https://www.instagram.com/p/{'a' * length}/"

    assert urls.validate_and_hash(raw, resolve=url_fakes.no_network)[2] == "instagram"


@pytest.mark.parametrize("path", [
    f"stories/alice/{CODE}/",
    "",
    "alice/",
    "alice/reels/",
    "explore/tags/food/",
    "p/",
    f"p/{'a' * 4}/",
    f"p/{'a' * 65}/",
    "reel/abc.def.ghi/",
    f"alice/tv/{CODE}/",
])
def test_validate_and_hash_instagram_non_post_path_is_invalid_url_without_naming_tiktok(path):
    e = err("https://www.instagram.com/" + path)

    assert (e.status, e.code) == (422, "invalid_url")
    assert "tiktok" not in e.message.lower()


@pytest.mark.parametrize("raw", [
    f"https://instagram.com.evil.com/reel/{CODE}/",
    f"https://notinstagram.com/reel/{CODE}/",
    f"https://help.instagram.com/reel/{CODE}/",
    f"https://evil.com/?u=instagram.com/reel/{CODE}/",
    f"https://www.instagram.com@evil.com/reel/{CODE}/",
    f"https://user:pass@www.instagram.com/reel/{CODE}/",
    f"https://www.instagram.com:8080/reel/{CODE}/",
    f"ftp://www.instagram.com/reel/{CODE}/",
])
def test_validate_and_hash_instagram_lookalike_or_unsafe_url_is_rejected(raw):
    e = err(raw)

    assert e.status == 422 and e.code in {"invalid_url", "host_not_allowed"}


@pytest.mark.parametrize("raw", [
    SHARE,
    "https://instagram.com/share/p/BAbcdef123/",
])
def test_validate_and_hash_share_link_is_resolved_then_normalized(raw):
    seen = []

    def resolve(u):
        seen.append(u)
        return f"https://www.instagram.com/alice/reel/{CODE}/?igsh=1"

    assert urls.validate_and_hash(raw, resolve=resolve) == (REEL, HASH, "instagram")
    assert seen == [raw]


def test_validate_and_hash_http_share_link_is_rejected_before_any_request():
    seen = []

    with pytest.raises(ApiError) as e:
        urls.validate_and_hash(SHARE.replace("https:", "http:"), resolve=seen.append)

    assert e.value.code == "invalid_url" and seen == []


@pytest.mark.parametrize("final", [LOGIN, "https://www.instagram.com/", "https://www.instagram.com/alice/"])
def test_validate_and_hash_share_link_resolving_to_non_post_is_unresolved_link(final):
    e = err(SHARE, resolve=lambda u: final)

    assert (e.status, e.code) == (422, "unresolved_link")
    assert "tiktok" not in e.message.lower()


def test_validate_and_hash_share_link_resolving_to_foreign_host_is_host_not_allowed():
    e = err(SHARE, resolve=lambda u: f"https://evil.example/reel/{CODE}/")

    assert (e.status, e.code) == (422, "host_not_allowed")


def test_validate_and_hash_share_link_real_resolver_follows_redirect(opener):
    opener({SHARE: url_fakes.redirect(REEL + "?igsh=1")})

    assert urls.validate_and_hash(SHARE) == (REEL, HASH, "instagram")


def test_validate_and_hash_share_link_real_resolver_login_page_is_unresolved_link(opener):
    opener({SHARE: url_fakes.redirect(LOGIN)})

    with pytest.raises(ApiError) as e:
        urls.validate_and_hash(SHARE)

    assert (e.value.status, e.value.code) == (422, "unresolved_link")


def test_validate_and_hash_share_link_real_resolver_does_not_request_foreign_host(opener):
    fake = opener({SHARE: url_fakes.redirect("https://evil.example/steal")})

    with pytest.raises(ApiError) as e:
        urls.validate_and_hash(SHARE)

    assert e.value.code == "host_not_allowed"
    assert "evil.example" not in fake.hosts()


@pytest.mark.parametrize("raw,resolved", [
    (url_fakes.FULL, None),
    (url_fakes.SHORT, url_fakes.FULL + "?_r=1"),
])
def test_validate_and_hash_tiktok_keeps_url_and_hash_and_adds_source(raw, resolved):
    result = urls.validate_and_hash(raw, resolve=lambda u: resolved)

    assert result == (url_fakes.FULL, url_fakes.EXPECTED_HASH, "tiktok")


def test_link_create_schema_has_no_source_and_video_out_has_it():
    from app.shared.schemas import LinkCreate, VideoOut

    assert "source" not in LinkCreate.model_fields
    assert "source" in VideoOut.model_fields
