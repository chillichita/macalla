"""Step 1.3, review 1 fixes (work docs/steps/1.3/fixes.md): hostile input, retry limit, empty patches, auth throttle."""
import http.client
import urllib.request

import pytest
from pydantic import ValidationError

from api_support import FULL, SHORT, TG_A, VIDEO_ID
from app.api import deps, urls
from app.api.errors import ApiError
from app.shared.schemas import LinkCreate, NotePatch, TagsPatch

# --- static: URL hardening (F1, F5, D3) -----------------------------------------------------------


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
    "http://vm.tiktok.com/ZM1/",  # D3: short hosts only over https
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


# --- static: schema limits (F1, F4) ---------------------------------------------------------------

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


# --- static: auth (F7, D5) ------------------------------------------------------------------------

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
    monkeypatch.setattr(deps.settings, "auth_fail_limit", 10)  # the real default; conftest raises it for other tests
    deps._FAILS.clear()
    try:
        assert [api_nodb.request("GET", "/api/videos", key="wrong").status_code for _ in range(10)] == [401] * 10
        r = api_nodb.request("GET", "/api/videos", key="wrong")
        assert r.status_code == 429 and r.json()["detail"]["code"] == "rate_limited" and "retry-after" in r.headers
        assert api_nodb.request("GET", "/api/videos").status_code != 200  # locked: the right key is refused too
    finally:
        deps._FAILS.clear()


def test_auth_throttle_is_on_by_default():
    from app.config import Settings

    assert Settings(_env_file=None).auth_fail_limit == 10


# --- live: retry limit, empty patches, NUL (D2, D4, F1) --------------------------------------------

@pytest.mark.docker
@pytest.mark.parametrize("count,code", [(0, 202), (2, 202), (3, 409)])
def test_retry_is_limited_to_three_attempts(api, count, code):
    v = api.seed_video(status="error", error_reason="boom", retry_count=count)
    r = api.request("POST", f"/api/videos/{v}/retry")
    assert r.status_code == code
    if code == 202:
        assert api.sql("select retry_count from videos where id=:i", i=v)[0][0] == count + 1
        assert api.queue.video_ids() == [v]
    else:
        assert r.json()["detail"]["code"] == "retry_limit" and api.queue.jobs == []
        assert api.video_row(v)[0] == "error"


@pytest.mark.docker
def test_repeating_the_link_cannot_bypass_the_retry_limit(api):
    v = api.post_link(FULL).json()["id"]
    api.sql("update videos set status='error', retry_count=3 where id=:i", i=v)
    body = api.post_link(FULL).json()
    assert body["requeued"] is False and body["status"] == "error" and len(api.queue.jobs) == 1


@pytest.mark.docker
@pytest.mark.parametrize("status", ["pending", "processing"])
def test_retry_of_active_video_is_409_not_retryable(api, status):
    v = api.seed_video(status=status)
    r = api.request("POST", f"/api/videos/{v}/retry")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_retryable"


@pytest.mark.docker
def test_empty_tags_patch_is_422_empty_patch_and_flag_stays_false(api):
    v = api.seed_video()
    r = api.request("PATCH", f"/api/videos/{v}/tags", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "empty_patch"
    assert api.video_row(v)[4] is False


@pytest.mark.docker
def test_note_patch_without_note_field_is_422_empty_patch(api):
    v = api.seed_video()
    r = api.request("PATCH", f"/api/videos/{v}/note", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "empty_patch"
    assert api.video_row(v)[4] is False


@pytest.mark.docker
def test_tags_patch_that_changes_nothing_keeps_edited_flag_false(api):
    v = api.seed_video()
    api.seed_tag(v, "mine", origin="user")
    r = api.request("PATCH", f"/api/videos/{v}/tags", json={"add": ["mine"], "remove": ["ghost"]})
    assert r.status_code == 200 and api.video_row(v)[4] is False


@pytest.mark.docker
def test_same_note_again_keeps_edited_flag_false(api):
    v = api.seed_video(user_note="same")
    assert api.request("PATCH", f"/api/videos/{v}/note", json={"note": "same"}).status_code == 200
    assert api.video_row(v)[4] is False


@pytest.mark.docker
def test_real_note_change_sets_edited_flag(api):
    v = api.seed_video(user_note="old")
    api.request("PATCH", f"/api/videos/{v}/note", json={"note": "new"})
    assert api.video_row(v)[4] is True


@pytest.mark.docker
@pytest.mark.parametrize("params", [{"q": "a\x00b"}, {"q": "x" * 201}, {"tag": ["t"] * 11}, {"tag": ["x" * 65]}, {"offset": 10_000_001}])
def test_oversized_or_nul_query_is_422_not_500(api, params):
    assert api.request("GET", "/api/videos", params=params).status_code == 422


@pytest.mark.docker
def test_note_with_nul_over_http_is_422_not_500(api):
    v = api.seed_video()
    assert api.request("PATCH", f"/api/videos/{v}/note", json={"note": "a\u0000b"}).status_code == 422


@pytest.mark.docker
@pytest.mark.parametrize("url", ["https://vm.tiktok.com/ZM\nabc/", "https://www.tiktok.com/@a\x00b/video/1"])
def test_hostile_link_over_http_is_422_and_creates_nothing(api, url):
    r = api.post_link(url)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_url"
    assert api.count("videos") == 0


@pytest.mark.docker
def test_two_parallel_posts_of_one_link_create_one_row_and_one_job(api):
    rs = api.gather([("POST", "/api/links", {"json": {"url": FULL}}) for _ in range(2)])
    assert sorted(r.status_code for r in rs) == [200, 201]
    assert api.count("videos") == 1 and len(api.queue.jobs) == 1


@pytest.mark.docker
def test_tags_patch_racing_a_delete_is_404_or_200_never_500(api):
    v = api.seed_video()
    rs = api.gather([
        ("PATCH", f"/api/videos/{v}/tags", {"json": {"add": ["x"]}}),
        ("DELETE", f"/api/videos/{v}", {}),
    ])
    assert all(r.status_code in (200, 204, 404) for r in rs)


@pytest.mark.docker
def test_parallel_tag_patches_cannot_exceed_ten_tags(api):
    v = api.seed_video()
    for i in range(9):
        api.seed_tag(v, f"t{i}")
    rs = api.gather([("PATCH", f"/api/videos/{v}/tags", {"json": {"add": [f"n{i}"]}}) for i in range(3)])
    assert sorted(r.status_code for r in rs).count(200) == 1
    assert len(api.link_rows(v)) == 10
