"""Step 1.3 static checks (A6-A9): TikTok URL validation, hashing, short-link resolving. No network, no DB."""
import hashlib
import socket
import urllib.error
import urllib.request
from email.message import Message

import pytest

from app.api import urls
from app.api.errors import ApiError

VID = "7300000000000000001"
FULL = f"https://www.tiktok.com/@alice/video/{VID}"
SHORT = "https://vm.tiktok.com/ZMabc123/"
EXPECTED_HASH = hashlib.sha256(f"tiktok:{VID}".encode()).hexdigest()


def err(call, *a, **kw) -> ApiError:
    with pytest.raises(ApiError) as e:
        call(*a, **kw)
    return e.value


def bad(call, *a):
    """check_host may raise ValueError or ApiError (plan: 'ValueError/ApiError')."""
    with pytest.raises((ValueError, ApiError)):
        call(*a)


# --- check_host ---------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    FULL, "http://www.tiktok.com/@a/video/1", "https://tiktok.com/@a/video/1", "https://m.tiktok.com/@a/video/1",
    "https://vm.tiktok.com/ZM1/", "https://vt.tiktok.com/ZT1/", "https://WWW.TikTok.COM/@a/video/1",
    "https://www.tiktok.com:443/@a/video/1", "http://www.tiktok.com:80/@a/video/1",
])
def test_check_host_allowed_url_passes(url):
    urls.check_host(url)


@pytest.mark.parametrize("url", [
    "ftp://www.tiktok.com/@a/video/1",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "https://youtube.com/watch?v=abc",
    "https://evil.com/?x=tiktok.com",
    "https://tiktok.com.evil.com/@a/video/1",
    "https://eviltiktok.com/@a/video/1",
    "https://user:pass@www.tiktok.com/@a/video/1",
    "https://www.tiktok.com@evil.com/@a/video/1",
    "https://127.0.0.1/@a/video/1",
    "https://[::1]/@a/video/1",
    "https://www.tiktok.com:8080/@a/video/1",
    "",
    "not a url",
])
def test_check_host_rejected_url_raises(url):
    bad(urls.check_host, url)


# --- parse_video / canonical_url / url_hash -----------------------------------------------------

@pytest.mark.parametrize("url", [FULL, FULL + "/", "https://m.tiktok.com/@bob.x_y/video/" + VID])
def test_parse_video_video_path_returns_user_and_id(url):
    user, vid = urls.parse_video(url)
    assert vid == VID and user


@pytest.mark.parametrize("url", [
    "https://www.tiktok.com/@alice",
    "https://www.tiktok.com/@alice/photo/" + VID,
    "https://www.tiktok.com/@alice/live",
    "https://www.tiktok.com/@alice/video/",
    "https://www.tiktok.com/@alice/video/abc",
    "https://www.tiktok.com/video/" + VID,
    "https://www.tiktok.com/",
])
def test_parse_video_non_video_path_is_invalid_url(url):
    e = err(urls.parse_video, url)
    assert e.code == "invalid_url" and e.status == 422


def test_canonical_url_builds_www_form():
    assert urls.canonical_url("alice", VID) == FULL


def test_url_hash_is_sha256_of_prefixed_video_id():
    h = urls.url_hash(VID)
    assert h == EXPECTED_HASH and len(h) == 64


def test_url_hash_differs_for_different_ids():
    assert urls.url_hash("1") != urls.url_hash("2")


# --- validate_and_hash (A6, A7) ------------------------------------------------------------------

def no_network(url):
    raise AssertionError(f"resolver must not be called for {url}")


def test_validate_and_hash_full_url_returns_canonical_and_hash_without_network():
    assert urls.validate_and_hash(FULL, resolve=no_network) == (FULL, EXPECTED_HASH)


@pytest.mark.parametrize("raw", [
    FULL + "?utm_source=x&is_from_webapp=1",
    FULL + "#frag",
    "https://m.tiktok.com/@alice/video/" + VID,
    "https://tiktok.com/@alice/video/" + VID + "/",
    "https://www.tiktok.com/@someone_else/video/" + VID,
])
def test_validate_and_hash_variants_of_same_video_share_hash_and_canonical(raw):
    assert urls.validate_and_hash(raw, resolve=no_network)[1] == EXPECTED_HASH


def test_validate_and_hash_short_link_matches_full_link_hash():
    seen = []

    def resolve(u):
        seen.append(u)
        return FULL + "?foo=1"

    url, h = urls.validate_and_hash(SHORT, resolve=resolve)
    assert seen == [SHORT] and h == EXPECTED_HASH
    assert url == FULL


def test_validate_and_hash_short_link_to_empty_author_matches_full_link_hash():
    # TikTok short links redirect to /@/video/<id>: no author in the path
    def resolve(u):
        return "https://www.tiktok.com/@/video/" + VID + "?_r=1&utm_source=short_fallback"

    url, h = urls.validate_and_hash(SHORT, resolve=resolve)
    assert h == EXPECTED_HASH
    assert url == "https://www.tiktok.com/@_/video/" + VID


def test_validate_and_hash_full_url_with_empty_author_is_accepted():
    assert urls.validate_and_hash("https://www.tiktok.com/@/video/" + VID, resolve=no_network)[1] == EXPECTED_HASH


def test_validate_and_hash_short_link_resolving_to_foreign_host_is_host_not_allowed():
    e = err(urls.validate_and_hash, SHORT, resolve=lambda u: "https://evil.example/@a/video/" + VID)
    assert (e.status, e.code) == (422, "host_not_allowed")


def test_validate_and_hash_short_link_resolving_to_non_video_is_422():
    e = err(urls.validate_and_hash, SHORT, resolve=lambda u: "https://www.tiktok.com/@alice")
    assert e.status == 422


@pytest.mark.parametrize("raw", [
    "ftp://www.tiktok.com/@a/video/1",
    "javascript:alert(1)",
    "https://youtube.com/watch?v=abc",
    "https://evil.com/?x=tiktok.com",
    "https://tiktok.com.evil.com/@a/video/1",
    "https://user:pass@www.tiktok.com/@a/video/1",
    "https://93.184.216.34/@a/video/1",
    "https://www.tiktok.com:8080/@a/video/1",
    "https://www.tiktok.com/@alice",
    "https://www.tiktok.com/@alice/photo/1",
    "https://www.tiktok.com/@alice/video/1?" + "x" * 2100,
    "",
])
def test_validate_and_hash_bad_url_is_422(raw):
    e = err(urls.validate_and_hash, raw, resolve=no_network)
    assert e.status == 422 and e.code in {"invalid_url", "host_not_allowed"}


def test_validate_and_hash_url_of_exactly_2048_chars_is_accepted():
    base = FULL + "?p="
    raw = base + "x" * (2048 - len(base))
    assert len(raw) == 2048
    assert urls.validate_and_hash(raw, resolve=no_network)[1] == EXPECTED_HASH


def test_validate_and_hash_url_of_2049_chars_is_invalid_url():
    base = FULL + "?p="
    raw = base + "x" * (2049 - len(base))
    assert err(urls.validate_and_hash, raw, resolve=no_network).code == "invalid_url"


# --- resolve_short_link with a fake opener (A8, A9) ----------------------------------------------

class Resp:
    def __init__(self, url, status=200):
        self.url, self.status, self.headers = url, status, Message()

    def getcode(self):
        return self.status

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def redirect(to, code=301):
    return ("redirect", code, to)


class FakeOpener:
    """script: url -> behavior | {"HEAD": behavior, "GET": behavior}. Unknown urls answer 200."""

    def __init__(self, script):
        self.script, self.calls = script, []

    def open(self, req, data=None, timeout=None):
        url = getattr(req, "full_url", req)
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        self.calls.append((method, url))
        b = self.script.get(url, ("ok",))
        if isinstance(b, dict):
            b = b[method]
        kind = b[0]
        if kind == "redirect":
            h = Message()
            if b[2] is not None:
                h["Location"] = b[2]
            raise urllib.error.HTTPError(url, b[1], "redirect", h, None)
        if kind == "status":
            raise urllib.error.HTTPError(url, b[1], "status", Message(), None)
        if kind == "raise":
            raise b[1]
        return Resp(url)

    def hosts(self):
        return {u.split("/")[2] for _m, u in self.calls}


@pytest.fixture
def opener(monkeypatch):
    def install(script):
        o = FakeOpener(script)
        monkeypatch.setattr(urllib.request, "build_opener", lambda *h: o)
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, data=None, timeout=None, **kw: o.open(req, data, timeout))
        monkeypatch.setattr(urls, "build_opener", lambda *h: o, raising=False)
        monkeypatch.setattr(urls, "urlopen", lambda req, data=None, timeout=None, **kw: o.open(req, data, timeout), raising=False)
        return o

    return install


def test_resolve_short_link_follows_redirect_to_video_url(opener):
    o = opener({SHORT: redirect(FULL + "?x=1")})
    final = urls.resolve_short_link(SHORT)
    assert urls.parse_video(final)[1] == VID
    assert o.hosts() <= urls.ALLOWED_HOSTS


def test_resolve_short_link_follows_chain_across_short_hosts(opener):
    opener({SHORT: redirect("https://vt.tiktok.com/ZT9/"), "https://vt.tiktok.com/ZT9/": redirect(FULL)})
    assert urls.parse_video(urls.resolve_short_link(SHORT))[1] == VID


def test_resolve_short_link_uses_head_first(opener):
    o = opener({SHORT: redirect(FULL)})
    urls.resolve_short_link(SHORT)
    assert o.calls[0] == ("HEAD", SHORT)


def test_resolve_short_link_falls_back_to_get_when_head_is_405(opener):
    o = opener({SHORT: {"HEAD": ("status", 405), "GET": redirect(FULL)}})
    final = urls.resolve_short_link(SHORT)
    assert ("GET", SHORT) in o.calls and urls.parse_video(final)[1] == VID


def test_resolve_short_link_redirect_to_foreign_host_is_host_not_allowed_and_not_requested(opener):
    o = opener({SHORT: redirect("https://evil.example/@a/video/1")})
    e = err(urls.resolve_short_link, SHORT)
    assert (e.status, e.code) == (422, "host_not_allowed")
    assert "evil.example" not in o.hosts() and o.hosts() <= urls.ALLOWED_HOSTS


def test_resolve_short_link_foreign_host_behind_intermediate_hop_is_not_requested(opener):
    mid = "https://vt.tiktok.com/ZT9/"
    o = opener({SHORT: redirect(mid), mid: redirect("http://evil.example/steal")})
    e = err(urls.resolve_short_link, SHORT)
    assert e.code == "host_not_allowed"
    assert "evil.example" not in o.hosts()


@pytest.mark.parametrize("target", ["ftp://vm.tiktok.com/x", "https://127.0.0.1/x", "https://vm.tiktok.com:8080/x", "https://u:p@vm.tiktok.com/x"])
def test_resolve_short_link_redirect_to_disallowed_form_is_422_and_not_requested(opener, target):
    o = opener({SHORT: redirect(target)})
    e = err(urls.resolve_short_link, SHORT)
    assert e.status == 422
    assert len(o.calls) <= 1 or all(u == SHORT for _m, u in o.calls)


@pytest.mark.parametrize("exc", [socket.timeout("timed out"), TimeoutError("t"), urllib.error.URLError("dns fail"), ConnectionResetError("reset")])
def test_resolve_short_link_network_failure_is_502_resolve_failed(opener, exc):
    opener({SHORT: ("raise", exc)})
    e = err(urls.resolve_short_link, SHORT)
    assert (e.status, e.code) == (502, "resolve_failed")


def test_resolve_short_link_more_than_5_redirects_is_unresolved_link(opener):
    hops = [SHORT] + [f"https://vm.tiktok.com/H{i}/" for i in range(1, 8)]
    script = {hops[i]: redirect(hops[i + 1]) for i in range(len(hops) - 1)}
    o = opener(script)
    e = err(urls.resolve_short_link, SHORT)
    assert (e.status, e.code) == (422, "unresolved_link")
    assert len({u for _m, u in o.calls}) <= 6


def test_resolve_short_link_exactly_5_redirects_is_accepted(opener):
    hops = [SHORT] + [f"https://vm.tiktok.com/H{i}/" for i in range(1, 5)]
    script = {hops[i]: redirect(hops[i + 1]) for i in range(len(hops) - 1)}
    script[hops[-1]] = redirect(FULL)  # 5th redirect lands on the video
    opener(script)
    assert urls.parse_video(urls.resolve_short_link(SHORT))[1] == VID


def test_resolve_short_link_redirect_without_location_is_unresolved_link(opener):
    opener({SHORT: redirect(None)})
    assert err(urls.resolve_short_link, SHORT).code == "unresolved_link"


def test_resolve_short_link_200_without_redirect_is_unresolved_link(opener):
    opener({SHORT: ("ok",)})
    assert err(urls.resolve_short_link, SHORT).code == "unresolved_link"


def test_resolve_short_link_final_url_not_a_video_is_unresolved_link(opener):
    opener({SHORT: redirect("https://www.tiktok.com/@alice")})
    assert err(urls.resolve_short_link, SHORT).code == "unresolved_link"


def test_resolve_short_link_error_message_does_not_leak_input_or_redirect_host(opener):
    opener({SHORT: redirect("https://evil.example/secret")})
    e = err(urls.resolve_short_link, SHORT)
    assert "evil.example" not in e.message and "ZMabc123" not in e.message
