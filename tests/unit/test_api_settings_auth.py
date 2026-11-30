"""GET and PATCH /api/settings refuse a request before they touch the database."""

import pytest

CALLS = [("GET", {}), ("PATCH", {"json": {"language": "uk"}})]


@pytest.mark.parametrize("method,body", CALLS, ids=["get", "patch"])
@pytest.mark.parametrize(
    "auth,status,code",
    [
        ({"key": None}, 401, "unauthorized"),
        ({"key": "wrong"}, 401, "unauthorized"),
        ({"tg": None}, 400, "bad_telegram_id"),
        ({"tg": "abc"}, 400, "bad_telegram_id"),
        ({"tg": 0}, 400, "bad_telegram_id"),
        ({"tg": 999}, 403, "forbidden"),
    ],
    ids=["no_key", "wrong_key", "no_telegram_id", "text_id", "zero_id", "stranger"],
)
def test_settings_request_without_a_valid_identity_is_refused(api_nodb, method, body, auth, status, code):
    r = api_nodb.request(method, "/api/settings", **auth, **body)

    assert r.status_code == status, r.text
    assert r.json()["detail"]["code"] == code
