"""Step 1.3: authentication and user identification, the cases that use a throwaway Postgres."""
import pytest

from api_support import FULL, TG_A

# --- docker: real database --------------------------------------------------------------------

@pytest.mark.parametrize("tg", [999999, "abc", None])
def test_rejected_telegram_id_creates_no_user_row(api, tg):
    r = api.request("GET", "/api/videos", tg=tg)
    assert r.status_code in (400, 403)
    assert api.count("users") == 0


def test_first_request_of_allowed_id_creates_exactly_one_user(api):
    assert api.request("GET", "/api/videos").status_code == 200
    assert api.count("users", "telegram_id=:t", t=TG_A) == 1


def test_repeated_requests_do_not_duplicate_user(api):
    for _ in range(3):
        api.request("GET", "/api/videos")
    assert api.count("users", "telegram_id=:t", t=TG_A) == 1


def test_ten_concurrent_first_requests_create_one_user_and_no_500(api):
    rs = api.gather([("GET", "/api/videos", {"tg": 333}) for _ in range(10)])
    assert [r.status_code for r in rs] == [200] * 10
    assert api.count("users", "telegram_id=333") == 1


def test_user_id_in_body_does_not_change_owner(api):
    other = api.user_id(222)
    r = api.post_link(body={"url": FULL, "user_id": other, "telegram_id": 222})
    assert r.status_code == 201
    owner = api.sql("select u.telegram_id from videos v join users u on u.id=v.user_id where v.id=:i", i=r.json()["id"])[0][0]
    assert owner == TG_A


def test_user_id_in_query_is_ignored_on_list(api):
    other = api.user_id(222)
    api.seed_video(222)
    r = api.request("GET", "/api/videos", params={"user_id": other})
    assert r.status_code == 200 and r.json()["total"] == 0


def test_valid_headers_on_empty_account_give_json_list_not_500(api):
    r = api.request("GET", "/api/videos")
    assert r.status_code == 200 and r.json() == {"items": [], "total": 0}
