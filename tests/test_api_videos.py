"""Step 1.3 read/edit endpoints against a throwaway Postgres (A16-A26, A28). Resolver, queue and Redis are fakes."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from api_support import FULL, SHORT, TG_A, TG_B, vid_url
from app.api.errors import ApiError

pytestmark = pytest.mark.docker


def ids(r):
    return [i["id"] for i in r.json()["items"]]


def search(api, q, **kw):
    r = api.request("GET", "/api/videos", params={"q": q}, **kw)
    assert r.status_code == 200, r.text
    return ids(r)


def patch_tags(api, vid, add=(), remove=(), **kw):
    return api.request("PATCH", f"/api/videos/{vid}/tags", json={"add": list(add), "remove": list(remove)}, **kw)


# --- A16 -----------------------------------------------------------------------------------------

def test_list_returns_only_current_users_videos_and_total(api):
    mine = [api.seed_video(TG_A) for _ in range(3)]
    api.seed_video(TG_B)
    r = api.request("GET", "/api/videos")
    assert r.status_code == 200 and r.json()["total"] == 3
    assert sorted(ids(r)) == sorted(mine)


def test_list_is_sorted_newest_first(api):
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    old = api.seed_video(created_at=now - timedelta(days=2))
    new = api.seed_video(created_at=now)
    mid = api.seed_video(created_at=now - timedelta(days=1))
    assert ids(api.request("GET", "/api/videos")) == [new, mid, old]


def test_list_items_have_null_transcript_but_detail_has_it(api):
    vid = api.seed_video(transcript="full text here")
    item = api.request("GET", "/api/videos").json()["items"][0]
    assert item["transcript"] is None
    assert api.request("GET", f"/api/videos/{vid}").json()["transcript"] == "full text here"


def test_list_status_filter_total_matches_filter(api):
    api.seed_video(status="done")
    e = api.seed_video(status="error")
    r = api.request("GET", "/api/videos", params={"status": "error"})
    assert ids(r) == [e] and r.json()["total"] == 1


def test_list_pagination_keeps_total_of_all_matches(api):
    for _ in range(5):
        api.seed_video()
    r = api.request("GET", "/api/videos", params={"limit": 2, "offset": 4})
    assert len(r.json()["items"]) == 1 and r.json()["total"] == 5


def test_list_default_limit_is_20(api):
    for _ in range(21):
        api.seed_video()
    r = api.request("GET", "/api/videos")
    assert len(r.json()["items"]) == 20 and r.json()["total"] == 21


def test_list_limit_100_is_accepted(api):
    assert api.request("GET", "/api/videos", params={"limit": 100}).status_code == 200


@pytest.mark.parametrize("params", [{"limit": 101}, {"limit": 0}, {"offset": -1}, {"limit": "x"}])
def test_list_bad_paging_is_422(api, params):
    assert api.request("GET", "/api/videos", params=params).status_code == 422


# --- A17 -----------------------------------------------------------------------------------------

def test_search_finds_substring_in_transcript_case_insensitively(api):
    v = api.seed_video(transcript="Hello Wonderful World")
    api.seed_video(transcript="nothing")
    assert search(api, "o WONDER") == [v]


def test_search_finds_substring_in_ai_summary(api):
    v = api.seed_video(ai_summary="A Great Recipe for soup")
    assert search(api, "great RECIPE") == [v]


def test_search_finds_substring_in_user_note(api):
    v = api.seed_video(user_note="Remember To Call")
    assert search(api, "to CALL") == [v]


def test_search_does_not_match_title(api):
    api.seed_video(title="UniqueTitleOnly", transcript="x")
    assert search(api, "uniquetitleonly") == []


def test_search_percent_is_literal(api):
    a = api.seed_video(transcript="sale is 100% off")
    api.seed_video(transcript="plain text without it")
    assert search(api, "%") == [a]


def test_search_underscore_is_literal(api):
    a = api.seed_video(transcript="snake a_b case")
    api.seed_video(transcript="axb should not match")
    assert search(api, "a_b") == [a]


def test_search_backslash_is_literal(api):
    a = api.seed_video(transcript=r"path c:\dir here")
    api.seed_video(transcript="no slashes")
    assert search(api, "\\") == [a]


def test_search_sql_injection_string_returns_empty_and_keeps_table(api):
    api.seed_video(transcript="keep me")
    r = api.request("GET", "/api/videos", params={"q": "'; DROP TABLE videos;--"})
    assert r.status_code == 200 and r.json()["items"] == []
    assert api.count("videos") == 1


def test_search_is_limited_to_current_user(api):
    api.seed_video(TG_B, transcript="secret pineapple")
    assert search(api, "pineapple") == []


def test_search_total_matches_filter(api):
    api.seed_video(transcript="cat")
    api.seed_video(transcript="cat again")
    api.seed_video(transcript="dog")
    assert api.request("GET", "/api/videos", params={"q": "cat"}).json()["total"] == 2


def test_search_query_can_use_the_trigram_index(api):
    # SEARCH_EXPR must be the exact expression of ix_videos_search_trgm
    from sqlalchemy.dialects import postgresql

    from app.db.models import SEARCH_EXPR

    expr = SEARCH_EXPR if isinstance(SEARCH_EXPR, str) else str(
        SEARCH_EXPR.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    from sqlalchemy import text

    with api.sync.begin() as c:
        c.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(r[0] for r in c.execute(text(f"EXPLAIN SELECT id FROM videos WHERE {expr} ILIKE '%привет%'")))
    assert "ix_videos_search_trgm" in plan, plan


# --- A19 -----------------------------------------------------------------------------------------

def test_tag_filter_with_several_tags_requires_all(api):
    both, only_a, only_b = api.seed_video(), api.seed_video(), api.seed_video()
    api.seed_tag(both, "a"); api.seed_tag(both, "b")
    api.seed_tag(only_a, "a"); api.seed_tag(only_b, "b", origin="ai")
    r = api.request("GET", "/api/videos", params=[("tag", "a"), ("tag", "b")])
    assert ids(r) == [both] and r.json()["total"] == 1


def test_tag_filter_single_tag_matches_user_and_ai_links(api):
    u, a = api.seed_video(), api.seed_video()
    api.seed_tag(u, "x", origin="user"); api.seed_tag(a, "x", origin="ai")
    assert sorted(ids(api.request("GET", "/api/videos", params={"tag": "x"}))) == sorted([u, a])


def test_tag_filter_normalizes_name(api):
    v = api.seed_video()
    api.seed_tag(v, "python")
    assert ids(api.request("GET", "/api/videos", params={"tag": "  PYTHON "})) == [v]


def test_tag_filter_ignores_other_users_tags_with_same_name(api):
    api.seed_tag(api.seed_video(TG_B), "shared")
    mine = api.seed_video(TG_A)
    r = api.request("GET", "/api/videos", params={"tag": "shared"})
    assert r.json()["items"] == [] and mine not in ids(r)


def test_tag_filter_skips_removed_links(api):
    v = api.seed_video()
    api.seed_tag(v, "gone", origin="ai", removed=True)
    assert api.request("GET", "/api/videos", params={"tag": "gone"}).json()["total"] == 0


@pytest.mark.parametrize("query", ["tag=%20", "tag=", "tag=a&tag=%E2%80%8B"])
def test_tag_filter_empty_after_normalization_is_422(api, query):
    api.seed_tag(api.seed_video(), "a")
    r = api.request("GET", f"/api/videos?{query}")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_request"


# --- A20 -----------------------------------------------------------------------------------------

def test_get_foreign_and_missing_video_give_identical_404(api):
    foreign = api.seed_video(TG_B)
    api.user_id(TG_A)
    r1 = api.request("GET", f"/api/videos/{foreign}")
    r2 = api.request("GET", "/api/videos/99999999")
    assert r1.status_code == r2.status_code == 404
    assert r1.json()["detail"]["code"] == "not_found" and r1.json() == r2.json()


def test_get_video_returns_full_video_out_shape(api):
    v = api.seed_video(title="t", author="au", duration_sec=12, ai_summary="s", user_note="n")
    api.seed_tag(v, "ai-one", origin="ai"); api.seed_tag(v, "mine", origin="user")
    b = api.request("GET", f"/api/videos/{v}").json()
    assert {"id", "url", "status", "error_reason", "title", "author", "duration_sec", "transcript", "ai_summary",
            "ai_tags", "user_tags", "user_note", "edited_by_user", "created_at"} <= set(b)
    assert b["ai_tags"] == ["ai-one"] and b["user_tags"] == ["mine"] and b["edited_by_user"] is False


def test_get_video_hides_removed_ai_tag(api):
    v = api.seed_video()
    api.seed_tag(v, "kept", origin="ai"); api.seed_tag(v, "dropped", origin="ai", removed=True)
    assert api.request("GET", f"/api/videos/{v}").json()["ai_tags"] == ["kept"]


# --- A21 -----------------------------------------------------------------------------------------

def test_tags_add_creates_user_link_and_marks_edited(api):
    v = api.seed_video()
    r = patch_tags(api, v, add=["Recipes"])
    assert r.status_code == 200 and r.json()["user_tags"] == ["recipes"] and r.json()["edited_by_user"] is True
    assert api.link_rows(v) == [("recipes", "user", False)]
    assert api.video_row(v)[4] is True


def test_tags_add_normalizes_and_deduplicates(api):
    v = api.seed_video()
    r = patch_tags(api, v, add=["  Foo   BAR ", "foo bar", "FOO bar", "a\x07b", "   "])
    assert r.status_code == 200
    assert sorted(r.json()["user_tags"]) == ["ab", "foo bar"]


def test_tags_add_turns_ai_link_into_user_link(api):
    v = api.seed_video()
    api.seed_tag(v, "cats", origin="ai")
    r = patch_tags(api, v, add=["cats"])
    assert api.link_rows(v) == [("cats", "user", False)]
    assert r.json()["user_tags"] == ["cats"] and r.json()["ai_tags"] == []


def test_tags_add_restores_removed_ai_link_as_user(api):
    v = api.seed_video()
    api.seed_tag(v, "cats", origin="ai", removed=True)
    patch_tags(api, v, add=["cats"])
    assert api.link_rows(v) == [("cats", "user", False)]


def test_tags_add_same_name_for_two_users_creates_separate_tag_rows(api):
    a, b = api.seed_video(TG_A), api.seed_video(TG_B)
    patch_tags(api, a, add=["shared"], tg=TG_A)
    patch_tags(api, b, add=["shared"], tg=TG_B)
    assert api.count("tags", "name='shared'") == 2


def test_tags_remove_user_link_deletes_row_but_keeps_tag(api):
    v = api.seed_video()
    api.seed_tag(v, "mine", origin="user")
    r = patch_tags(api, v, remove=["mine"])
    assert r.status_code == 200 and r.json()["user_tags"] == []
    assert api.link_rows(v) == []
    assert api.count("tags", "name='mine'") == 1


def test_tags_remove_ai_link_marks_removed_and_hides_everywhere(api):
    v = api.seed_video()
    api.seed_tag(v, "bad", origin="ai")
    r = patch_tags(api, v, remove=["BAD"])
    assert r.status_code == 200 and r.json()["ai_tags"] == []
    assert api.link_rows(v) == [("bad", "ai", True)]
    assert api.request("GET", "/api/videos", params={"tag": "bad"}).json()["total"] == 0
    assert api.request("GET", f"/api/videos/{v}").json()["ai_tags"] == []


def test_tags_name_in_add_and_remove_is_422_invalid_tags_and_changes_nothing(api):
    v = api.seed_video()
    api.seed_tag(v, "keep", origin="ai")
    r = patch_tags(api, v, add=["Same", "new"], remove=["same"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_tags"
    assert api.link_rows(v) == [("keep", "ai", False)]
    assert api.video_row(v)[4] is False


def test_tags_name_of_33_chars_is_422_and_32_is_accepted(api):
    v = api.seed_video()
    r = patch_tags(api, v, add=["x" * 33])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_tags"
    assert api.link_rows(v) == []
    assert patch_tags(api, v, add=["x" * 32]).status_code == 200


def test_tags_more_than_10_active_is_422_and_changes_nothing(api):
    v = api.seed_video()
    for i in range(9):
        api.seed_tag(v, f"t{i}")
    r = patch_tags(api, v, add=["n1", "n2"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_tags"
    assert len(api.link_rows(v)) == 9


def test_tags_exactly_10_active_is_accepted(api):
    v = api.seed_video()
    for i in range(9):
        api.seed_tag(v, f"t{i}")
    assert patch_tags(api, v, add=["last"]).status_code == 200
    assert len(api.link_rows(v)) == 10


def test_tags_removed_links_do_not_count_toward_limit(api):
    v = api.seed_video()
    for i in range(9):
        api.seed_tag(v, f"t{i}")
    api.seed_tag(v, "old", origin="ai", removed=True)
    assert patch_tags(api, v, add=["fresh"]).status_code == 200


def test_tags_limit_counts_result_after_remove_in_same_request(api):
    v = api.seed_video()
    for i in range(10):
        api.seed_tag(v, f"t{i}")
    assert patch_tags(api, v, add=["new"], remove=["t0"]).status_code == 200


# --- A22 -----------------------------------------------------------------------------------------

def test_note_is_saved_and_ai_summary_untouched(api):
    v = api.seed_video(ai_summary="summary")
    r = api.request("PATCH", f"/api/videos/{v}/note", json={"note": "my note"})
    assert r.status_code == 200 and r.json()["user_note"] == "my note" and r.json()["ai_summary"] == "summary"
    row = api.video_row(v)
    assert row[2] == "my note" and row[3] == "summary" and row[4] is True


@pytest.mark.parametrize("value", [None, ""])
def test_note_null_or_empty_string_clears_note(api, value):
    v = api.seed_video(user_note="old")
    r = api.request("PATCH", f"/api/videos/{v}/note", json={"note": value})
    assert r.status_code == 200 and not r.json()["user_note"]
    assert not api.video_row(v)[2]


def test_note_of_4000_chars_is_accepted_and_4001_is_422(api):
    v = api.seed_video()
    assert api.request("PATCH", f"/api/videos/{v}/note", json={"note": "n" * 4000}).status_code == 200
    r = api.request("PATCH", f"/api/videos/{v}/note", json={"note": "n" * 4001})
    assert r.status_code == 422 and api.video_row(v)[2] == "n" * 4000


# --- A23 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["pending", "processing", "done", "error"])
def test_delete_in_any_status_is_204_and_removes_row_and_links(api, status):
    v = api.seed_video(status=status)
    api.seed_tag(v, "a"); api.seed_tag(v, "b", origin="ai")
    r = api.request("DELETE", f"/api/videos/{v}")
    assert r.status_code == 204 and r.content == b""
    assert api.video_row(v) is None
    assert api.count("video_tags", "video_id=:v", v=v) == 0


def test_delete_keeps_users_tags_rows(api):
    v = api.seed_video()
    api.seed_tag(v, "a")
    api.request("DELETE", f"/api/videos/{v}")
    assert api.count("tags", "name='a'") == 1


def test_delete_twice_and_get_after_delete_are_404(api):
    v = api.seed_video()
    api.request("DELETE", f"/api/videos/{v}")
    assert api.request("DELETE", f"/api/videos/{v}").status_code == 404
    assert api.request("GET", f"/api/videos/{v}").status_code == 404


def test_delete_foreign_video_is_404_and_row_remains(api):
    v = api.seed_video(TG_B)
    api.user_id(TG_A)
    assert api.request("DELETE", f"/api/videos/{v}", tg=TG_A).status_code == 404
    assert api.video_row(v) is not None


# --- A24 -----------------------------------------------------------------------------------------

def test_retry_error_video_is_202_pending_with_one_job(api):
    v = api.seed_video(status="error", error_reason="boom")
    r = api.request("POST", f"/api/videos/{v}/retry")
    assert r.status_code == 202 and r.json()["status"] == "pending" and r.json()["error_reason"] is None
    assert api.video_row(v)[:2] == ("pending", None)
    assert api.queue.video_ids() == [v]


@pytest.mark.parametrize("status", ["pending", "processing", "done"])
def test_retry_non_error_video_is_409_not_retryable_without_job(api, status):
    v = api.seed_video(status=status)
    r = api.request("POST", f"/api/videos/{v}/retry")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_retryable"
    assert api.queue.jobs == [] and api.video_row(v)[0] == status


def test_two_concurrent_retries_enqueue_exactly_one_job(api):
    v = api.seed_video(status="error", error_reason="boom")
    rs = api.gather([("POST", f"/api/videos/{v}/retry", {}) for _ in range(2)])
    assert sorted(r.status_code for r in rs) == [202, 409]
    assert api.queue.video_ids() == [v]


def test_retry_foreign_and_missing_video_are_404(api):
    v = api.seed_video(TG_B, status="error")
    api.user_id(TG_A)
    assert api.request("POST", f"/api/videos/{v}/retry").status_code == 404
    assert api.request("POST", "/api/videos/99999999/retry").status_code == 404
    assert api.queue.jobs == []


def test_retry_enqueue_failure_is_503_and_row_is_error_queue_unavailable(api):
    v = api.seed_video(status="error", error_reason="boom")
    api.queue.fail = True
    r = api.request("POST", f"/api/videos/{v}/retry")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "queue_unavailable"
    assert api.video_row(v)[:2] == ("error", "queue_unavailable")


def test_retry_enqueue_failure_does_not_spend_a_retry(api):
    v = api.seed_video(status="error", error_reason="boom", retry_count=2)
    api.queue.fail = True
    for _ in range(2):  # the second call must not hit retry_limit
        assert api.request("POST", f"/api/videos/{v}/retry").status_code == 503
    assert api.sql("select retry_count from videos where id=:i", i=v)[0][0] == 2


# --- A25 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None),
    ("PATCH", "/tags", {"add": ["intruder"]}),
    ("PATCH", "/tags", {"remove": ["secret"]}),
    ("PATCH", "/note", {"note": "hacked"}),
    ("DELETE", "", None),
    ("POST", "/retry", None),
])
def test_other_users_video_is_404_for_every_endpoint_and_stays_unchanged(api, method, suffix, body):
    b = api.seed_video(TG_B, status="error", error_reason="boom", user_note="orig", ai_summary="s")
    api.seed_tag(b, "secret", origin="user"); api.seed_tag(b, "aitag", origin="ai")
    api.user_id(TG_A)
    before = (api.video_row(b), api.link_rows(b))
    kw = {"json": body} if body is not None else {}
    r = api.request(method, f"/api/videos/{b}{suffix}", tg=TG_A, **kw)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert (api.video_row(b), api.link_rows(b)) == before
    assert api.queue.jobs == []


# --- A28 -----------------------------------------------------------------------------------------

def _rate_limited(api):
    for i in range(10):
        api.post_link(vid_url(i))
    return api.post_link("https://www.tiktok.com/@leakyname/video/1")


def _host_not_allowed(api):
    api.resolver.mapping[SHORT] = "https://evil-redirect.example/@a/video/1"
    return api.post_link(SHORT)


def _unresolved(api):
    api.resolver.mapping[SHORT] = ApiError(422, "unresolved_link", "Link is not a TikTok video")
    return api.post_link(SHORT)


def _resolve_failed(api):
    api.resolver.mapping[SHORT] = ApiError(502, "resolve_failed", "Could not resolve link")
    return api.post_link(SHORT)


def _queue_unavailable(api):
    api.queue.fail = True
    return api.post_link(FULL)


def _limiter_unavailable(api):
    api.redis.down = True
    return api.post_link(FULL)


def _not_retryable(api):
    return api.request("POST", f"/api/videos/{api.seed_video(status='done')}/retry")


def _invalid_tags(api):
    return patch_tags(api, api.seed_video(), add=["same"], remove=["same"])


TRIGGERS = {
    "unauthorized": (401, lambda a: a.request("GET", "/api/videos", key="sekret-key-xyz"), ["sekret-key-xyz"]),
    "bad_telegram_id": (400, lambda a: a.request("GET", "/api/videos", tg="sneaky-id"), ["sneaky-id"]),
    "forbidden": (403, lambda a: a.request("GET", "/api/videos", tg=987654), ["987654"]),
    "not_found": (404, lambda a: a.request("GET", "/api/videos/99999999"), []),
    "not_retryable": (409, _not_retryable, []),
    "rate_limited": (429, _rate_limited, ["leakyname"]),
    "invalid_url": (422, lambda a: a.post_link("https://secret-host.example/private?token=abc"),
                    ["secret-host.example", "token=abc", "private"]),
    "host_not_allowed": (422, _host_not_allowed, ["evil-redirect.example", "ZMabc123", "vm.tiktok.com"]),
    "unresolved_link": (422, _unresolved, ["ZMabc123"]),
    "invalid_tags": (422, _invalid_tags, []),
    "resolve_failed": (502, _resolve_failed, ["ZMabc123"]),
    "queue_unavailable": (503, _queue_unavailable, ["queue-secret-host", "6379", "ConnectionError"]),
    "rate_limiter_unavailable": (503, _limiter_unavailable, ["redis-secret-host", "6379", "ConnectionError"]),
}


@pytest.mark.parametrize("code", sorted(TRIGGERS))
def test_error_body_has_only_code_and_message_and_leaks_nothing(api, code):
    status, trigger, forbidden = TRIGGERS[code]
    r = trigger(api)
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"detail"}
    assert set(body["detail"]) == {"code", "message"} and body["detail"]["code"] == code
    msg = body["detail"]["message"]
    assert isinstance(msg, str) and msg
    for frag in forbidden:
        assert frag not in r.text
    assert not re.search(r"Traceback|[A-Za-z]:\\|/usr/|/app/|\.py", r.text)


def test_rate_limited_response_carries_retry_after_header(api):
    r = _rate_limited(api)
    assert r.status_code == 429 and r.headers.get("retry-after", "").isdigit()
