"""GET /api/tags and several status values in GET /api/videos."""

from datetime import datetime, timedelta, timezone

import pytest
from api_support import TG_A, TG_B

NOW = datetime(2025, 1, 1, tzinfo=timezone.utc)
STATUSES = ["pending", "processing", "done", "error"]
BOTH = ["pending", "processing"]


def tags(api, tg=TG_A, **params) -> dict:
    r = api.request("GET", "/api/tags", params=params, tg=tg)
    assert r.status_code == 200, r.text
    return r.json()


def tagged(api, n, *names, tg=TG_A, **cols) -> list[int]:
    ids = [api.seed_video(tg, **cols) for _ in range(n)]
    for v in ids:
        for name in names:
            api.seed_tag(v, name)
    return ids


def pairs(body) -> list[tuple[str, int]]:
    return [(i["name"], i["count"]) for i in body["items"]]


def listing(api, tg=TG_A, **params) -> dict:
    r = api.request("GET", "/api/videos", params=params, tg=tg)
    assert r.status_code == 200, r.text
    return r.json()


def got(body) -> list[int]:
    return [i["id"] for i in body["items"]]


def test_list_tags_returns_names_with_video_counts(api):
    tagged(api, 2, "soup")

    assert tags(api) == {"items": [{"name": "soup", "count": 2}], "total": 1}


def test_list_tags_counts_automatic_and_own_tags_together(api):
    a, b = api.seed_video(), api.seed_video()
    api.seed_tag(a, "soup", origin="ai")
    api.seed_tag(b, "soup", origin="user")
    api.seed_tag(b, "auto", origin="ai")

    assert pairs(tags(api)) == [("soup", 2), ("auto", 1)]


@pytest.mark.parametrize("status", STATUSES)
def test_list_tags_counts_videos_of_every_status(api, status):
    tagged(api, 1, "soup", status=status)

    assert pairs(tags(api)) == [("soup", 1)]


def test_list_tags_orders_by_count_then_name(api):
    for name, n in (("delta", 1), ("charlie", 2), ("bravo", 2), ("echo", 3), ("alpha", 1)):
        tagged(api, n, name)

    assert pairs(tags(api)) == [("echo", 3), ("bravo", 2), ("charlie", 2), ("alpha", 1), ("delta", 1)]


def test_list_tags_does_not_count_removed_links(api):
    tagged(api, 1, "soup")
    gone = api.seed_video()
    api.seed_tag(gone, "soup", origin="ai", removed=True)
    api.seed_tag(gone, "only-removed", origin="ai", removed=True)

    assert tags(api) == {"items": [{"name": "soup", "count": 1}], "total": 1}


def test_list_tags_leaves_out_a_tag_without_videos(api):
    tagged(api, 1, "soup")
    api.sql("insert into tags(user_id,name) values (:u,'orphan')", u=api.user_id(TG_A))

    assert pairs(tags(api)) == [("soup", 1)] and tags(api)["total"] == 1


def test_list_tags_forgets_a_tag_after_its_last_video_was_deleted(api):
    (v,) = tagged(api, 1, "soup")
    assert api.request("DELETE", f"/api/videos/{v}").status_code == 204

    assert tags(api) == {"items": [], "total": 0}


def test_list_tags_returns_and_counts_only_the_current_users_tags(api):
    tagged(api, 1, "soup")
    tagged(api, 3, "soup", "secret", tg=TG_B)

    assert tags(api) == {"items": [{"name": "soup", "count": 1}], "total": 1}
    assert pairs(tags(api, tg=TG_B)) == [("secret", 3), ("soup", 3)]


@pytest.mark.parametrize("tg", [TG_A, 333], ids=["with_videos", "never_seen"])
def test_list_tags_of_a_user_without_tags_is_empty(api, tg):
    api.seed_video(TG_A)
    tagged(api, 1, "secret", tg=TG_B)

    assert tags(api, tg=tg) == {"items": [], "total": 0}


def eleven(api):
    v = api.seed_video()
    for i in range(11):
        api.seed_tag(v, f"t{i:02}")


def test_list_tags_default_page_is_the_first_ten(api):
    eleven(api)

    body = tags(api)

    assert [i["name"] for i in body["items"]] == [f"t{i:02}" for i in range(10)] and body["total"] == 11


@pytest.mark.parametrize(
    "params,names",
    [({"limit": 2}, ["t00", "t01"]), ({"limit": 2, "offset": 2}, ["t02", "t03"]), ({"offset": 10}, ["t10"]),
     ({"offset": 11}, []), ({"limit": 1}, ["t00"]), ({"limit": 100}, [f"t{i:02}" for i in range(11)])],
    ids=["limit", "offset", "last", "past_the_end", "limit_min", "limit_max"],
)
def test_list_tags_pages_keep_the_total_of_all_tags(api, params, names):
    eleven(api)

    body = tags(api, **params)

    assert [i["name"] for i in body["items"]] == names and body["total"] == 11


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"limit": -1}, {"limit": "x"}, {"offset": -1}])
def test_list_tags_bad_paging_is_422(api, params):
    assert api.request("GET", "/api/tags", params=params).status_code == 422


def one_of_each(api, tg=TG_A, **cols) -> dict[str, int]:
    return {s: api.seed_video(tg, status=s, **cols) for s in STATUSES}


def test_list_with_two_statuses_returns_videos_with_either(api):
    ids = one_of_each(api)

    body = listing(api, status=BOTH)

    assert sorted(got(body)) == sorted([ids["pending"], ids["processing"]]) and body["total"] == 2


@pytest.mark.parametrize("status", STATUSES)
def test_list_with_one_status_returns_only_that_status(api, status):
    ids = one_of_each(api)

    body = listing(api, status=status)

    assert got(body) == [ids[status]] and body["total"] == 1


def test_list_with_every_status_returns_every_video(api):
    ids = one_of_each(api)

    assert sorted(got(listing(api, status=STATUSES))) == sorted(ids.values())


def test_list_with_a_repeated_status_returns_each_video_once(api):
    v = api.seed_video(status="pending")

    body = listing(api, status=["pending", "pending"])

    assert got(body) == [v] and body["total"] == 1


def test_list_with_two_statuses_returns_only_the_current_users_videos(api):
    mine = api.seed_video(TG_A, status="pending")
    one_of_each(api, tg=TG_B)

    body = listing(api, status=BOTH)

    assert got(body) == [mine] and body["total"] == 1


def test_list_with_two_statuses_pages_newest_first_across_both(api):
    old = api.seed_video(status="pending", created_at=NOW - timedelta(days=2))
    new = api.seed_video(status="pending", created_at=NOW)
    mid = api.seed_video(status="processing", created_at=NOW - timedelta(days=1))
    api.seed_video(status="done", created_at=NOW)

    pages = [listing(api, status=BOTH, limit=2, offset=n) for n in (0, 2)]

    assert [got(p) for p in pages] == [[new, mid], [old]] and [p["total"] for p in pages] == [3, 3]


def test_list_with_two_statuses_and_no_match_is_empty(api):
    api.seed_video(status="done")

    body = listing(api, status=BOTH)

    assert got(body) == [] and body["total"] == 0


def test_search_respects_two_statuses(api):
    ids = one_of_each(api, title="alpha")

    body = listing(api, q="alpha", status=BOTH)

    assert sorted(got(body)) == sorted([ids["pending"], ids["processing"]]) and body["total"] == 2


def test_tag_list_respects_two_statuses(api):
    ids = one_of_each(api)
    for v in ids.values():
        api.seed_tag(v, "soup")

    body = listing(api, tag="soup", status=BOTH)

    assert sorted(got(body)) == sorted([ids["pending"], ids["processing"]]) and body["total"] == 2


@pytest.mark.parametrize("status", [["pending", "bogus"], ["bogus", "pending"], ["pending", ""]])
def test_list_with_an_unknown_status_among_several_is_422(api, status):
    assert api.request("GET", "/api/videos", params={"status": status}).status_code == 422
