"""GET and PATCH /api/settings per user, and the original language in the answers about videos."""

import pytest
from api_support import TG_A, TG_B

EMPTY = {"language": None, "summary_language": None}


def seed(api, tg, language=None, summary=None) -> None:
    api.user_id(tg)
    api.sql("update users set language=:l, summary_language=:s where telegram_id=:t", l=language, s=summary, t=tg)


def stored(api, tg=TG_A) -> tuple:
    (row,) = api.sql("select language, summary_language from users where telegram_id=:t", t=tg)
    return tuple(row)


def get(api, tg=TG_A) -> dict:
    r = api.request("GET", "/api/settings", tg=tg)
    assert r.status_code == 200, r.text
    return r.json()


def patch(api, body, tg=TG_A):
    return api.request("PATCH", "/api/settings", json=body, tg=tg)


def test_get_settings_of_a_new_user_has_chosen_nothing(api):
    assert get(api) == EMPTY
    assert stored(api) == (None, None)


@pytest.mark.parametrize("language,summary", [("ru", "uk"), ("uk", "ru"), ("uk", None), (None, "ru")])
def test_get_settings_returns_the_stored_values(api, language, summary):
    seed(api, TG_A, language, summary)

    assert get(api) == {"language": language, "summary_language": summary}


@pytest.mark.parametrize("field", ["language", "summary_language"])
@pytest.mark.parametrize("value", ["ru", "uk"])
def test_patch_settings_one_field_saves_it_and_returns_both(api, field, value):
    r = patch(api, {field: value})

    assert r.status_code == 200, r.text
    assert r.json() == {**EMPTY, field: value}
    assert get(api) == {**EMPTY, field: value}


def test_patch_settings_both_fields_at_once(api):
    r = patch(api, {"language": "uk", "summary_language": "ru"})

    assert r.status_code == 200 and r.json() == {"language": "uk", "summary_language": "ru"}, r.text
    assert stored(api) == ("uk", "ru")


@pytest.mark.parametrize(
    "change,after", [({"language": "uk"}, ("uk", "ru")), ({"summary_language": "uk"}, ("ru", "uk"))],
    ids=["language", "summary"],
)
def test_patch_settings_leaves_the_other_field_as_it_was(api, change, after):
    seed(api, TG_A, "ru", "ru")

    r = patch(api, change)

    assert r.status_code == 200, r.text
    assert (r.json()["language"], r.json()["summary_language"]) == after == stored(api)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"json": {}},
        {"json": {"language": "de"}},
        {"json": {"language": "RU"}},
        {"json": {"language": ""}},
        {"json": {"language": None}},
        {"json": {"language": 1}},
        {"json": {"language": ["uk"]}},
        {"json": {"summary_language": "ua"}},
        {"json": {"summary_language": None}},
        {"json": {"unknown": "uk"}},
        {"json": {"language": "uk", "summary_language": "de"}},
        {"json": ["uk"]},
        {"content": b"not json", "headers": {"Content-Type": "application/json"}},
        {},
    ],
    ids=["empty_object", "other_language", "upper_case", "empty_string", "null", "number", "list_value",
         "other_summary", "null_summary", "unknown_field", "one_of_two_bad", "list_body", "not_json", "no_body"],
)
def test_patch_settings_invalid_body_is_422_and_changes_nothing(api, kwargs):
    seed(api, TG_A, "ru", "ru")

    r = api.request("PATCH", "/api/settings", **kwargs)

    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_request", r.text
    assert stored(api) == ("ru", "ru")


def test_get_settings_shows_each_user_only_their_own(api):
    seed(api, TG_A, "uk", "uk")
    seed(api, TG_B, "ru", "ru")

    assert (get(api, TG_A)["language"], get(api, TG_B)["language"]) == ("uk", "ru")


def test_patch_settings_changes_only_the_row_of_the_caller(api):
    seed(api, TG_A, "ru", "ru")
    seed(api, TG_B, "ru", "ru")

    r = patch(api, {"language": "uk", "summary_language": "uk"}, tg=TG_A)

    assert r.status_code == 200, r.text
    assert stored(api, TG_A) == ("uk", "uk") and stored(api, TG_B) == ("ru", "ru")


@pytest.mark.parametrize("field", ["user_id", "telegram_id"])
def test_patch_settings_ignores_or_refuses_another_user_named_in_the_body(api, field):
    seed(api, TG_A, "ru", "ru")
    seed(api, TG_B, "ru", "ru")
    other = api.user_id(TG_B) if field == "user_id" else TG_B

    r = patch(api, {"language": "uk", field: other}, tg=TG_A)

    assert r.status_code in (200, 422), r.text
    assert stored(api, TG_B) == ("ru", "ru")


def video_out(api, vid, tg=TG_A) -> dict:
    r = api.request("GET", f"/api/videos/{vid}", tg=tg)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("code", ["en", "uk", None])
def test_video_answer_carries_the_original_language(api, code):
    vid = api.seed_video(original_language=code)

    body = video_out(api, vid)

    assert "original_language" in body and body["original_language"] == code


@pytest.mark.parametrize("params", [{}, {"q": "борщ"}], ids=["list", "search"])
def test_video_list_and_search_carry_the_original_language_of_own_videos(api, params):
    mine = api.seed_video(title="борщ", original_language="pl")
    api.seed_video(TG_B, title="борщ", original_language="de")

    r = api.request("GET", "/api/videos", params=params)

    assert r.status_code == 200, r.text
    assert [(i["id"], i["original_language"]) for i in r.json()["items"]] == [(mine, "pl")]


def test_video_answer_keeps_the_original_language_apart_from_the_recognized_one(api):
    vid = api.seed_video(language="ru", original_language="en")

    assert video_out(api, vid)["original_language"] == "en"
