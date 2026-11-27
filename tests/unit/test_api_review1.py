import asyncio
import http.client
import urllib.request
from types import SimpleNamespace

import pytest
from api_support import FULL, SHORT, VIDEO_ID
from pydantic import ValidationError

from app.api import deps, routes, urls
from app.api.errors import ApiError
from app.shared.schemas import LinkCreate, NotePatch, TagsPatch


def no_net(url):
    raise AssertionError("resolver must not be called")


@pytest.mark.parametrize("raw", [
    "https://vm.tiktok.com/ZM\nabc/",
    "https://vm.tiktok.com/ZM\tabc/",
    "https://www.tiktok.com/@a\x00b/video/1",
    "https://www.tiktok.com/@a b/video/1",
    "https://www.tiktok.com/@alice/video/١٢٣",
    "https://www.tiktok.com/@alice/video/0123",
    "https://www.tiktok.com/@a%00b/video/1",
    "https://www.tiktok.com/@" + "a" * 65 + "/video/1",
    "http://vm.tiktok.com/ZM1/",
    "http://vt.tiktok.com/ZT1/",
])
def test_validate_and_hash_rejects_hostile_or_ambiguous_url(raw):
    with pytest.raises(ApiError) as e:
        urls.validate_and_hash(raw, resolve=no_net)
    assert (e.value.status, e.value.code) == (422, "invalid_url")


def test_leading_zero_id_cannot_make_a_second_hash_for_the_same_video():
    assert urls.validate_and_hash(FULL, resolve=no_net)[1] != ""
    with pytest.raises(ApiError):
        urls.validate_and_hash(FULL.replace(VIDEO_ID, "0" + VIDEO_ID), resolve=no_net)


def test_check_host_rejects_non_ascii_host():
    with pytest.raises(ApiError):
        urls.check_host("https://vm.tiktokK.com/x")


def test_redirect_to_plain_http_short_host_is_not_followed(monkeypatch):
    calls = []

    class Op:
        def open(self, req, data=None, timeout=None):
            import urllib.error
            from email.message import Message

            calls.append(req.full_url)
            h = Message()
            h["Location"] = "http://vt.tiktok.com/ZT9/"
            raise urllib.error.HTTPError(req.full_url, 301, "r", h, None)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: Op())
    with pytest.raises(ApiError) as e:
        urls.resolve_short_link(SHORT)
    assert e.value.status == 422 and calls == [SHORT]


@pytest.mark.parametrize("exc", [http.client.InvalidURL("bad"), http.client.BadStatusLine("x"), ValueError("v")])
def test_http_client_errors_are_resolve_failed_not_500(monkeypatch, exc):
    class Op:
        def open(self, req, data=None, timeout=None):
            raise exc

    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: Op())
    with pytest.raises(ApiError) as e:
        urls.resolve_short_link(SHORT)
    assert (e.value.status, e.value.code) == (502, "resolve_failed")


def test_resolver_total_deadline_stops_the_chain(monkeypatch):
    monkeypatch.setattr(urls, "TOTAL_TIMEOUT", -1)

    class Op:
        def open(self, *a, **kw):
            raise AssertionError("no request after the deadline")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: Op())
    with pytest.raises(ApiError) as e:
        urls.resolve_short_link(SHORT)
    assert (e.value.status, e.value.code) == (502, "resolve_failed")


def test_resolver_opener_ignores_proxy_from_environment(monkeypatch):
    seen = []
    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: seen.extend(h) or (_ for _ in ()).throw(ApiError(502, "resolve_failed")))
    with pytest.raises(ApiError):
        urls.resolve_short_link(SHORT)
    proxy = [h for h in seen if isinstance(h, urllib.request.ProxyHandler)]
    assert proxy and proxy[0].proxies == {}


def test_note_with_nul_is_rejected():
    with pytest.raises(ValidationError):
        NotePatch(note="a\x00b")


@pytest.mark.parametrize("kw", [
    {"add": ["x"] * 51}, {"remove": ["x"] * 51}, {"add": ["x" * 65]}, {"remove": ["x" * 65]},
])
def test_tags_patch_bounds_list_and_item_size(kw):
    with pytest.raises(ValidationError):
        TagsPatch(**kw)


def test_link_url_body_is_bounded_but_leaves_the_2048_rule_to_validate_and_hash():
    LinkCreate(url="x" * 8192)
    with pytest.raises(ValidationError):
        LinkCreate(url="x" * 8193)


@pytest.mark.parametrize("tg", ["+111", " 111", "1_11", "0"])
def test_telegram_id_must_be_plain_ascii_digits(api_nodb, tg):
    assert api_nodb.request("GET", "/api/videos", tg=tg).status_code == 400


def test_non_ascii_digits_in_telegram_id_are_400(api_nodb):
    r = api_nodb.request("GET", "/api/videos", tg=None, headers={"X-Telegram-Id": "１１１".encode()})
    assert r.status_code == 400


def test_docs_and_openapi_are_closed_by_default(api_nodb):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert api_nodb.request("GET", path, key=None, tg=None).status_code == 404


def test_failed_keys_from_one_ip_end_in_429_even_for_the_right_key(api_nodb, monkeypatch):
    # Restore the real limit, which conftest raises for other tests.
    monkeypatch.setattr(deps.settings, "auth_fail_limit", 10)
    deps._FAILS.clear()
    try:
        assert [api_nodb.request("GET", "/api/videos", key="wrong").status_code for _ in range(10)] == [401] * 10
        r = api_nodb.request("GET", "/api/videos", key="wrong")
        assert r.status_code == 429 and r.json()["detail"]["code"] == "rate_limited" and "retry-after" in r.headers
        # Once locked, even the right key is refused.
        assert api_nodb.request("GET", "/api/videos").status_code != 200
    finally:
        deps._FAILS.clear()


def test_auth_throttle_is_on_by_default():
    from app.config import Settings

    assert Settings(_env_file=None).auth_fail_limit == 10


def test_enqueue_failure_update_is_filtered_by_owner():
    seen = []

    class Session:
        async def execute(self, q):
            seen.append(q.compile())

        async def commit(self):
            pass

    class Queue:
        def enqueue(self, *a, **kw):
            raise RuntimeError("down")

    with pytest.raises(ApiError):
        asyncio.run(routes._enqueue(Session(), Queue(), SimpleNamespace(id=77), 5, False))

    (q,) = seen
    assert "videos.user_id = " in str(q) and 77 in q.params.values()
