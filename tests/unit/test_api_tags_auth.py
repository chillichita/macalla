"""GET /api/tags is closed to requests without the API key or from users who are not allowed."""

import pytest


@pytest.mark.parametrize("key", [None, "wrong"], ids=["missing", "wrong"])
def test_list_tags_without_a_valid_api_key_is_401(api_nodb, key):
    r = api_nodb.request("GET", "/api/tags", key=key)

    assert r.status_code == 401 and r.json()["detail"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    "tg,status,code", [(None, 400, "bad_telegram_id"), ("abc", 400, "bad_telegram_id"), (999999, 403, "forbidden")]
)
def test_list_tags_without_an_allowed_telegram_id_is_refused(api_nodb, tg, status, code):
    r = api_nodb.request("GET", "/api/tags", tg=tg)

    assert r.status_code == status and r.json()["detail"]["code"] == code
