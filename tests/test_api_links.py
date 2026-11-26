"""Step 1.3 POST /api/links against a throwaway Postgres (A4, A6-A15). Resolver, queue and Redis are fakes."""
import hashlib

import pytest

from api_support import FULL, SHORT, TG_A, TG_B, VIDEO_ID, vid_url
from app.api.errors import ApiError

pytestmark = pytest.mark.docker

EXPECTED_HASH = hashlib.sha256(f"tiktok:{VIDEO_ID}".encode()).hexdigest()


def err(r):
    return r.json()["detail"]


def retry_count(api, vid):
    return api.sql("select retry_count from videos where id=:i", i=vid)[0][0]


# --- A10 -----------------------------------------------------------------------------------------

def test_new_link_returns_201_pending_row_and_one_job(api):
    r = api.post_link(FULL)
    body = r.json()
    assert r.status_code == 201
    assert body["status"] == "pending" and body["duplicate"] is False and body["requeued"] is False
    assert api.video_row(body["id"])[0] == "pending"
    assert api.queue.video_ids() == [body["id"]]


def test_new_link_job_targets_process_video_by_string_path(api):
    api.post_link(FULL)
    assert api.queue.jobs[0][0] == "app.worker.tasks.process_video"


def test_new_link_stores_canonical_url_and_sha256_hash(api):
    vid = api.post_link(f"{FULL}?utm=x#f").json()["id"]
    url, h = api.sql("select url, url_hash from videos where id=:i", i=vid)[0]
    assert url == FULL and h == EXPECTED_HASH


def test_link_result_exposes_id_status_url_duplicate_requeued(api):
    body = api.post_link(FULL).json()
    assert {"id", "status", "url", "duplicate", "requeued"} <= set(body)


def test_source_other_than_tiktok_is_422_invalid_url(api):
    r = api.post_link(body={"url": FULL, "source": "youtube"})
    assert r.status_code == 422 and err(r)["code"] == "invalid_url"
    assert api.count("videos") == 0


def test_source_tiktok_explicit_is_accepted(api):
    assert api.post_link(body={"url": FULL, "source": "tiktok"}).status_code == 201


def test_missing_url_field_is_422_and_creates_nothing(api):
    assert api.post_link(body={}).status_code == 422
    assert api.count("videos") == 0


# --- A6 ------------------------------------------------------------------------------------------

def test_short_link_after_full_link_is_duplicate_with_same_id(api):
    first = api.post_link(FULL).json()
    r = api.post_link(SHORT)
    assert r.status_code == 200 and r.json()["id"] == first["id"] and r.json()["duplicate"] is True
    assert api.count("videos") == 1
    assert api.resolver.calls == [SHORT]


def test_full_link_after_short_link_is_duplicate_with_same_id(api):
    first = api.post_link(SHORT).json()
    r = api.post_link(FULL)
    assert r.json()["id"] == first["id"] and r.json()["duplicate"] is True
    assert api.count("videos") == 1


def test_short_link_stores_hash_of_resolved_video(api):
    vid = api.post_link(SHORT).json()["id"]
    assert api.sql("select url_hash from videos where id=:i", i=vid)[0][0] == EXPECTED_HASH


@pytest.mark.parametrize("variant", [
    FULL + "?utm_source=a&is_from_webapp=1",
    FULL + "#x",
    f"https://m.tiktok.com/@alice/video/{VIDEO_ID}",
    f"https://tiktok.com/@bob/video/{VIDEO_ID}",
])
def test_variant_of_same_video_is_duplicate(api, variant):
    first = api.post_link(FULL).json()
    r = api.post_link(variant)
    assert r.status_code == 200 and r.json()["id"] == first["id"]
    assert api.count("videos") == 1


def test_duplicate_with_other_author_does_not_overwrite_stored_url(api):
    vid = api.post_link(FULL).json()["id"]
    api.post_link(f"https://www.tiktok.com/@bob/video/{VIDEO_ID}")
    assert api.sql("select url from videos where id=:i", i=vid)[0][0] == FULL


def test_full_link_does_not_call_resolver(api):
    api.post_link(FULL)
    assert api.resolver.calls == []


# --- A7 (via HTTP) -------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "ftp://www.tiktok.com/@a/video/1",
    "javascript:alert(1)",
    "https://youtube.com/watch?v=1",
    "https://evil.com/?x=tiktok.com",
    "https://tiktok.com.evil.com/@a/video/1",
    "https://user:pass@www.tiktok.com/@a/video/1",
    "https://93.184.216.34/@a/video/1",
    "https://www.tiktok.com:8080/@a/video/1",
    "https://www.tiktok.com/@alice",
    "https://www.tiktok.com/@alice/photo/1",
    "https://www.tiktok.com/@a/video/1?" + "x" * 2100,
])
def test_invalid_url_is_422_and_creates_nothing(api, url):
    r = api.post_link(url)
    assert r.status_code == 422 and err(r)["code"] in {"invalid_url", "host_not_allowed"}
    assert api.count("videos") == 0 and api.queue.jobs == []


# --- A8 / A9 -------------------------------------------------------------------------------------

def test_short_link_resolving_to_foreign_host_is_422_host_not_allowed(api):
    api.resolver.mapping[SHORT] = "https://evil.example/@a/video/1"
    r = api.post_link(SHORT)
    assert r.status_code == 422 and err(r)["code"] == "host_not_allowed"
    assert api.count("videos") == 0


@pytest.mark.parametrize("exc,status,code", [
    (ApiError(502, "resolve_failed", "x"), 502, "resolve_failed"),
    (ApiError(422, "unresolved_link", "x"), 422, "unresolved_link"),
    (ApiError(422, "host_not_allowed", "x"), 422, "host_not_allowed"),
])
def test_resolver_failure_maps_to_status_creates_nothing_and_spends_limit(api, exc, status, code):
    api.resolver.mapping[SHORT] = exc
    r = api.post_link(SHORT)
    assert (r.status_code, err(r)["code"]) == (status, code)
    assert api.count("videos") == 0 and api.queue.jobs == []
    assert api.redis.total() == 1


@pytest.mark.parametrize("final", ["https://www.tiktok.com/@alice", "https://www.tiktok.com/@alice/photo/1"])
def test_short_link_resolving_to_non_video_is_422_and_creates_nothing(api, final):
    api.resolver.mapping[SHORT] = final
    r = api.post_link(SHORT)
    assert r.status_code == 422
    assert api.count("videos") == 0


# --- A11 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["pending", "processing", "done"])
def test_repeat_link_in_non_error_status_is_duplicate_not_requeued(api, status):
    first = api.post_link(FULL).json()
    api.sql("update videos set status=:s where id=:i", s=status, i=first["id"])
    r = api.post_link(FULL)
    body = r.json()
    assert r.status_code == 200 and body["id"] == first["id"]
    assert body["duplicate"] is True and body["requeued"] is False and body["status"] == status
    assert api.count("videos") == 1
    assert api.queue.video_ids() == [first["id"]]  # only the original job


# --- A12 -----------------------------------------------------------------------------------------

def test_repeat_link_in_error_status_requeues_and_clears_error(api):
    first = api.post_link(FULL).json()
    api.sql("update videos set status='error', error_reason='boom' where id=:i", i=first["id"])
    r = api.post_link(FULL)
    body = r.json()
    assert r.status_code == 200 and body["duplicate"] is True and body["requeued"] is True
    assert body["id"] == first["id"] and body["status"] == "pending"
    status, reason = api.video_row(first["id"])[:2]
    assert (status, reason) == ("pending", None)
    assert api.queue.video_ids() == [first["id"], first["id"]]


def test_repeat_short_link_in_error_status_requeues(api):
    first = api.post_link(FULL).json()
    api.sql("update videos set status='error', error_reason='boom' where id=:i", i=first["id"])
    assert api.post_link(SHORT).json()["requeued"] is True


# --- A13 -----------------------------------------------------------------------------------------

def test_same_link_from_two_users_creates_two_rows_and_two_jobs(api):
    a = api.post_link(FULL, tg=TG_A)
    b = api.post_link(FULL, tg=TG_B)
    assert a.status_code == 201 and b.status_code == 201
    assert a.json()["id"] != b.json()["id"] and b.json()["duplicate"] is False
    assert api.count("videos") == 2 and len(api.queue.jobs) == 2


# --- A14 -----------------------------------------------------------------------------------------

def test_eleventh_link_within_a_minute_is_429_with_retry_after(api):
    for i in range(10):
        assert api.post_link(vid_url(i)).status_code == 201
    r = api.post_link(vid_url(99))
    assert r.status_code == 429 and err(r)["code"] == "rate_limited"
    assert "retry-after" in {k.lower() for k in r.headers}
    assert api.count("videos") == 10


def test_rate_limit_is_independent_per_user(api):
    for i in range(10):
        api.post_link(vid_url(i), tg=TG_A)
    assert api.post_link(vid_url(50), tg=TG_B).status_code == 201


def test_invalid_urls_count_toward_rate_limit(api):
    for _ in range(10):
        assert api.post_link("https://youtube.com/x").status_code == 422
    assert api.post_link(FULL).status_code == 429


def test_rate_limit_is_checked_before_body_validation(api):
    for _ in range(10):
        api.post_link(body={})
    assert api.post_link(body={}).status_code == 429


def test_redis_down_is_503_rate_limiter_unavailable_and_creates_nothing(api):
    api.redis.down = True
    r = api.post_link(FULL)
    assert r.status_code == 503 and err(r)["code"] == "rate_limiter_unavailable"
    assert api.count("videos") == 0 and api.queue.jobs == []


def test_unauthenticated_requests_do_not_consume_user_limit(api):
    for _ in range(12):
        api.post_link(FULL, key="wrong")
    assert api.post_link(FULL).status_code == 201


# --- A15 -----------------------------------------------------------------------------------------

def test_enqueue_failure_is_503_and_marks_row_error_queue_unavailable(api):
    api.queue.fail = True
    r = api.post_link(FULL)
    assert r.status_code == 503 and err(r)["code"] == "queue_unavailable"
    rows = api.sql("select status, error_reason from videos")
    assert [tuple(x) for x in rows] == [("error", "queue_unavailable")]


def test_repeat_after_enqueue_failure_requeues_the_same_row(api):
    api.queue.fail = True
    api.post_link(FULL)
    vid = api.sql("select id from videos")[0][0]
    api.queue.fail = False
    r = api.post_link(FULL)
    assert r.status_code == 200 and r.json()["requeued"] is True and r.json()["id"] == vid
    assert api.queue.video_ids() == [vid]
    assert api.video_row(vid)[:2] == ("pending", None)


def test_enqueue_failure_on_requeue_of_error_row_is_503_and_row_is_error_again(api):
    first = api.post_link(FULL).json()
    api.sql("update videos set status='error', error_reason='boom' where id=:i", i=first["id"])
    api.queue.fail = True
    r = api.post_link(FULL)
    assert r.status_code == 503
    assert api.video_row(first["id"])[:2] == ("error", "queue_unavailable")
    assert retry_count(api, first["id"]) == 0


def test_enqueue_failure_of_new_link_does_not_decrement_retry_count(api):
    api.queue.fail = True
    api.post_link(FULL)
    assert api.sql("select retry_count from videos")[0][0] == 0


@pytest.mark.parametrize("repeat", [False, True], ids=["new_link", "requeue"])
def test_enqueue_failure_leaves_row_already_taken_by_worker(api, repeat):
    if repeat:
        vid = api.post_link(FULL).json()["id"]
        api.sql("update videos set status='error', error_reason='boom' where id=:i", i=vid)
    api.queue.fail_after_write = lambda i: api.sql("update videos set status='processing' where id=:i", i=i)
    assert api.post_link(FULL).status_code == 503
    vid = api.queue.video_ids()[-1]
    assert api.video_row(vid)[:2] == ("processing", None)
    assert retry_count(api, vid) == int(repeat)  # the job is running, so the retry stays spent
