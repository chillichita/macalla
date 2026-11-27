"""Step 1.3: authentication, user identification, openapi (A1-A5, A26). No database: a rejected request
must never touch it."""
import re

import pytest

from api_support import ALLOWED, FULL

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
