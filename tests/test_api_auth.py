"""Step 1.3: authentication, user identification, openapi (A1-A5, A26). Tests with `api_nodb` need no database
(a rejected request must never touch it); the `docker` ones use a throwaway Postgres."""
import re

import pytest

from api_support import ALLOWED, FULL, TG_A

ENDPOINTS = [
    ("GET", "/api/videos", {}),
    ("GET", "/api/videos/1", {}),
    ("POST", "/api/links", {"json": {"url": FULL}}),
    ("PATCH", "/api/videos/1/tags", {"json": {"add": ["a"]}}),
    ("PATCH", "/api/videos/1/note", {"json": {"note": "x"}}),
    ("DELETE", "/api/videos/1", {}),
    ("POST", "/api/videos/1/retry", {}),
]
ids = [f"{m} {p}" for m, p, _ in ENDPOINTS]


def code(r):
    return r.json()["detail"]["code"]


# --- A1 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("method,path,kw", ENDPOINTS, ids=ids)
def test_endpoint_without_api_key_is_401_unauthorized(api_nodb, method, path, kw):
    r = api_nodb.request(method, path, key=None, **kw)
    assert r.status_code == 401 and code(r) == "unauthorized"


@pytest.mark.parametrize("method,path,kw", ENDPOINTS, ids=ids)
def test_endpoint_with_wrong_api_key_is_401_unauthorized(api_nodb, method, path, kw):
    r = api_nodb.request(method, path, key="wrong", **kw)
    assert r.status_code == 401 and code(r) == "unauthorized"


def test_api_key_with_non_ascii_bytes_is_401_not_500(api_nodb):
    r = api_nodb.request("GET", "/api/videos", key="ключ-тест".encode("utf-8"))
    assert r.status_code == 401 and code(r) == "unauthorized"


def test_api_key_that_is_prefix_of_real_key_is_401(api_nodb):
    assert api_nodb.request("GET", "/api/videos", key="test-ke").status_code == 401


def test_api_key_check_runs_before_telegram_id_check(api_nodb):
    r = api_nodb.request("GET", "/api/videos", key="wrong", tg="not-a-number")
    assert r.status_code == 401


# --- A2 (no DB needed: rejection happens before any user row is touched) ----------------------

@pytest.mark.parametrize("tg", ["abc", "0", "-5", "1.5"])
def test_telegram_id_invalid_is_400_bad_telegram_id(api_nodb, tg):
    r = api_nodb.request("GET", "/api/videos", tg=tg)
    assert r.status_code == 400 and code(r) == "bad_telegram_id"


def test_telegram_id_missing_is_400_bad_telegram_id(api_nodb):
    r = api_nodb.request("GET", "/api/videos", tg=None)
    assert r.status_code == 400 and code(r) == "bad_telegram_id"


def test_telegram_id_not_in_allowed_list_is_403_forbidden(api_nodb):
    r = api_nodb.request("GET", "/api/videos", tg=999999)
    assert r.status_code == 403 and code(r) == "forbidden"


def test_empty_allowed_list_forbids_everyone(api_nodb, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [])
    for tg in ALLOWED:
        assert api_nodb.request("GET", "/api/videos", tg=tg).status_code == 403


def test_forbidden_user_is_rejected_before_rate_limit_is_spent(api_nodb):
    api_nodb.request("POST", "/api/links", tg=999999, json={"url": FULL})
    assert api_nodb.redis.total() == 0


@pytest.mark.parametrize("key", [None, "wrong"])
def test_unauthenticated_post_link_does_not_spend_rate_limit(api_nodb, key):
    api_nodb.request("POST", "/api/links", key=key, json={"url": FULL})
    assert api_nodb.redis.total() == 0


# --- A5 / A26 ------------------------------------------------------------------------------------

def test_health_needs_no_headers(api_nodb):
    r = api_nodb.request("GET", "/health", tg=None, key=None)
    assert r.status_code == 200


def test_openapi_lists_all_endpoints_with_methods(api_nodb):
    paths = api_nodb.app.openapi()["paths"]
    expected = {
        "/api/links": {"post"},
        "/api/videos": {"get"},
        "/api/videos/{video_id}": {"get", "delete"},
        "/api/videos/{video_id}/tags": {"patch"},
        "/api/videos/{video_id}/note": {"patch"},
        "/api/videos/{video_id}/retry": {"post"},
    }
    # the path parameter name is not fixed by the plan: normalise it before comparing
    norm = {re.sub(r"\{[^}]+\}", "{video_id}", p): set(ops) for p, ops in paths.items()}
    for p, methods in expected.items():
        assert methods <= norm.get(p, set()), f"{p}: {norm.get(p)}"


# --- docker: real database --------------------------------------------------------------------

@pytest.mark.docker
@pytest.mark.parametrize("tg", [999999, "abc", None])
def test_rejected_telegram_id_creates_no_user_row(api, tg):
    r = api.request("GET", "/api/videos", tg=tg)
    assert r.status_code in (400, 403)
    assert api.count("users") == 0


@pytest.mark.docker
def test_first_request_of_allowed_id_creates_exactly_one_user(api):
    assert api.request("GET", "/api/videos").status_code == 200
    assert api.count("users", "telegram_id=:t", t=TG_A) == 1


@pytest.mark.docker
def test_repeated_requests_do_not_duplicate_user(api):
    for _ in range(3):
        api.request("GET", "/api/videos")
    assert api.count("users", "telegram_id=:t", t=TG_A) == 1


@pytest.mark.docker
def test_ten_concurrent_first_requests_create_one_user_and_no_500(api):
    rs = api.gather([("GET", "/api/videos", {"tg": 333}) for _ in range(10)])
    assert [r.status_code for r in rs] == [200] * 10
    assert api.count("users", "telegram_id=333") == 1


@pytest.mark.docker
def test_user_id_in_body_does_not_change_owner(api):
    other = api.user_id(222)
    r = api.post_link(body={"url": FULL, "user_id": other, "telegram_id": 222})
    assert r.status_code == 201
    owner = api.sql("select u.telegram_id from videos v join users u on u.id=v.user_id where v.id=:i", i=r.json()["id"])[0][0]
    assert owner == TG_A


@pytest.mark.docker
def test_user_id_in_query_is_ignored_on_list(api):
    other = api.user_id(222)
    api.seed_video(222)
    r = api.request("GET", "/api/videos", params={"user_id": other})
    assert r.status_code == 200 and r.json()["total"] == 0


@pytest.mark.docker
def test_valid_headers_on_empty_account_give_json_list_not_500(api):
    r = api.request("GET", "/api/videos")
    assert r.status_code == 200 and r.json() == {"items": [], "total": 0}
