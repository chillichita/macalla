"""Step 1.3, review 1 fixes (local/work/steps/1.3/fixes.md): retry limit, empty patches, NUL, races."""
import pytest

from api_support import FULL

# --- live: retry limit, empty patches, NUL (D2, D4, F1) --------------------------------------------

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


def test_repeating_the_link_cannot_bypass_the_retry_limit(api):
    v = api.post_link(FULL).json()["id"]
    api.sql("update videos set status='error', retry_count=3 where id=:i", i=v)
    body = api.post_link(FULL).json()
    assert body["requeued"] is False and body["status"] == "error" and len(api.queue.jobs) == 1


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_retry_of_active_video_is_409_not_retryable(api, status):
    v = api.seed_video(status=status)
    r = api.request("POST", f"/api/videos/{v}/retry")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_retryable"


def test_empty_tags_patch_is_422_empty_patch_and_flag_stays_false(api):
    v = api.seed_video()
    r = api.request("PATCH", f"/api/videos/{v}/tags", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "empty_patch"
    assert api.video_row(v)[4] is False


def test_note_patch_without_note_field_is_422_empty_patch(api):
    v = api.seed_video()
    r = api.request("PATCH", f"/api/videos/{v}/note", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "empty_patch"
    assert api.video_row(v)[4] is False


def test_tags_patch_that_changes_nothing_keeps_edited_flag_false(api):
    v = api.seed_video()
    api.seed_tag(v, "mine", origin="user")
    r = api.request("PATCH", f"/api/videos/{v}/tags", json={"add": ["mine"], "remove": ["ghost"]})
    assert r.status_code == 200 and api.video_row(v)[4] is False


def test_same_note_again_keeps_edited_flag_false(api):
    v = api.seed_video(user_note="same")
    assert api.request("PATCH", f"/api/videos/{v}/note", json={"note": "same"}).status_code == 200
    assert api.video_row(v)[4] is False


def test_real_note_change_sets_edited_flag(api):
    v = api.seed_video(user_note="old")
    api.request("PATCH", f"/api/videos/{v}/note", json={"note": "new"})
    assert api.video_row(v)[4] is True


@pytest.mark.parametrize("params", [{"q": "a\x00b"}, {"q": "x" * 201}, {"tag": ["t"] * 11}, {"tag": ["x" * 65]}, {"offset": 10_000_001}])
def test_oversized_or_nul_query_is_422_not_500(api, params):
    assert api.request("GET", "/api/videos", params=params).status_code == 422


def test_note_with_nul_over_http_is_422_not_500(api):
    v = api.seed_video()
    assert api.request("PATCH", f"/api/videos/{v}/note", json={"note": "a\u0000b"}).status_code == 422


@pytest.mark.parametrize("url", ["https://vm.tiktok.com/ZM\nabc/", "https://www.tiktok.com/@a\x00b/video/1"])
def test_hostile_link_over_http_is_422_and_creates_nothing(api, url):
    r = api.post_link(url)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_url"
    assert api.count("videos") == 0


def test_two_parallel_posts_of_one_link_create_one_row_and_one_job(api):
    rs = api.gather([("POST", "/api/links", {"json": {"url": FULL}}) for _ in range(2)])
    assert sorted(r.status_code for r in rs) == [200, 201]
    assert api.count("videos") == 1 and len(api.queue.jobs) == 1


def test_tags_patch_racing_a_delete_is_404_or_200_never_500(api):
    v = api.seed_video()
    rs = api.gather([
        ("PATCH", f"/api/videos/{v}/tags", {"json": {"add": ["x"]}}),
        ("DELETE", f"/api/videos/{v}", {}),
    ])
    assert all(r.status_code in (200, 204, 404) for r in rs)


def test_parallel_tag_patches_cannot_exceed_ten_tags(api):
    v = api.seed_video()
    for i in range(9):
        api.seed_tag(v, f"t{i}")
    rs = api.gather([("PATCH", f"/api/videos/{v}/tags", {"json": {"add": [f"n{i}"]}}) for i in range(3)])
    assert sorted(r.status_code for r in rs).count(200) == 1
    assert len(api.link_rows(v)) == 10
