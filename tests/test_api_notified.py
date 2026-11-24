"""Step 1.5-B: videos.notified_at through the API (N1 schema, N3-N6). Docker tests use a throwaway Postgres
(resolver, queue and Redis are fakes); the static ones need no database."""
from datetime import datetime, timezone

import pytest

from api_support import FULL, TG_A, TG_B

LONG_AGO = datetime(2025, 1, 1, tzinfo=timezone.utc)


def notified(api, vid):
    return api.sql("select notified_at from videos where id=:v", v=vid)[0][0]


def ids(r):
    return [i["id"] for i in r.json()["items"]]


# --- N1 / N6 static -----------------------------------------------------------------------------


def test_video_out_has_optional_notified_at_defaulting_to_none():
    from app.shared.schemas import VideoOut

    f = VideoOut.model_fields["notified_at"]

    assert f.is_required() is False and f.default is None


def test_openapi_lists_post_notified_path():
    from app.api.main import app

    paths = app.openapi()["paths"]

    matches = [p for p in paths if p.startswith("/api/videos/") and p.endswith("/notified")]
    assert len(matches) == 1 and "post" in paths[matches[0]]


@pytest.mark.parametrize("key,tg,status,code", [(None, TG_A, 401, "unauthorized"), ("wrong", TG_A, 401, "unauthorized"), ("test-key", "abc", 400, "bad_telegram_id"), ("test-key", 999999, 403, "forbidden")])
def test_notified_endpoint_rejects_bad_credentials_before_database(api_nodb, key, tg, status, code):
    r = api_nodb.request("POST", "/api/videos/1/notified", key=key, tg=tg)

    assert r.status_code == status and r.json()["detail"]["code"] == code


# --- N3 -----------------------------------------------------------------------------------------


@pytest.mark.docker
@pytest.mark.parametrize("status", ["done", "error"])
def test_notified_final_video_gets_timestamp_and_204(api, status):
    v = api.seed_video(status=status)

    r = api.request("POST", f"/api/videos/{v}/notified")

    assert r.status_code == 204 and r.content == b""
    assert notified(api, v) is not None


@pytest.mark.docker
def test_notified_repeat_call_keeps_first_timestamp(api):
    v = api.seed_video(status="done")
    api.request("POST", f"/api/videos/{v}/notified")
    first = notified(api, v)

    r = api.request("POST", f"/api/videos/{v}/notified")

    assert r.status_code == 204 and notified(api, v) == first


@pytest.mark.docker
@pytest.mark.parametrize("status", ["pending", "processing"])
def test_notified_non_final_video_is_204_and_unchanged(api, status):
    v = api.seed_video(status=status)

    r = api.request("POST", f"/api/videos/{v}/notified")

    assert r.status_code == 204 and notified(api, v) is None


@pytest.mark.docker
def test_notified_foreign_video_is_404_not_found_and_untouched(api):
    v = api.seed_video(TG_B, status="done")

    r = api.request("POST", f"/api/videos/{v}/notified")

    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert notified(api, v) is None


@pytest.mark.docker
def test_notified_missing_video_is_404_same_body_as_foreign(api):
    foreign = api.seed_video(TG_B, status="done")

    a = api.request("POST", f"/api/videos/{foreign}/notified")
    b = api.request("POST", "/api/videos/99999999/notified")

    assert b.status_code == 404 and a.json() == b.json()


@pytest.mark.docker
def test_notified_error_response_has_only_code_and_message(api):
    r = api.request("POST", "/api/videos/99999999/notified")

    assert set(r.json()["detail"]) == {"code", "message"}


@pytest.mark.docker
def test_video_detail_exposes_notified_at(api):
    v = api.seed_video(status="done", notified_at=LONG_AGO)

    body = api.request("GET", f"/api/videos/{v}").json()

    assert body["notified_at"] is not None
    assert api.request("GET", f"/api/videos/{api.seed_video(status='done')}").json()["notified_at"] is None


# --- N4 -----------------------------------------------------------------------------------------


@pytest.mark.docker
def test_list_unnotified_returns_only_final_unmarked_videos_of_current_user(api):
    d = api.seed_video(status="done")
    e = api.seed_video(status="error")
    api.seed_video(status="done", notified_at=LONG_AGO)
    api.seed_video(status="pending")
    api.seed_video(status="processing")
    api.seed_video(TG_B, status="done")

    r = api.request("GET", "/api/videos", params={"unnotified": "true"})

    assert r.status_code == 200
    assert sorted(ids(r)) == sorted([d, e]) and r.json()["total"] == 2


@pytest.mark.docker
def test_list_unnotified_respects_limit_and_total_matches_filter(api):
    for _ in range(3):
        api.seed_video(status="done")
    api.seed_video(status="done", notified_at=LONG_AGO)

    r = api.request("GET", "/api/videos", params={"unnotified": "true", "limit": 2})

    assert len(r.json()["items"]) == 2 and r.json()["total"] == 3


@pytest.mark.docker
def test_list_unnotified_is_newest_first(api):
    old = api.seed_video(status="done", created_at=datetime(2025, 1, 1, tzinfo=timezone.utc))
    new = api.seed_video(status="done", created_at=datetime(2025, 2, 1, tzinfo=timezone.utc))

    assert ids(api.request("GET", "/api/videos", params={"unnotified": "true"})) == [new, old]


@pytest.mark.docker
def test_list_without_unnotified_param_still_returns_everything(api):
    for st in ("done", "pending"):
        api.seed_video(status=st)
    api.seed_video(status="done", notified_at=LONG_AGO)

    assert api.request("GET", "/api/videos").json()["total"] == 3


@pytest.mark.docker
def test_list_unnotified_false_returns_everything(api):
    api.seed_video(status="done", notified_at=LONG_AGO)
    api.seed_video(status="pending")

    assert api.request("GET", "/api/videos", params={"unnotified": "false"}).json()["total"] == 2


# --- N5 -----------------------------------------------------------------------------------------


@pytest.mark.docker
def test_retry_of_error_video_resets_notified_at(api):
    v = api.seed_video(status="error", error_reason="boom", notified_at=LONG_AGO)

    assert api.request("POST", f"/api/videos/{v}/retry").status_code == 202

    assert notified(api, v) is None


@pytest.mark.docker
def test_repeat_link_for_error_video_resets_notified_at(api):
    first = api.post_link(FULL).json()
    api.sql("update videos set status='error', error_reason='boom', notified_at=:t where id=:i", t=LONG_AGO, i=first["id"])

    assert api.post_link(FULL).json()["requeued"] is True

    assert notified(api, first["id"]) is None


@pytest.mark.docker
def test_repeat_link_for_done_video_keeps_notified_at(api):
    first = api.post_link(FULL).json()
    api.sql("update videos set status='done', notified_at=:t where id=:i", t=LONG_AGO, i=first["id"])

    assert api.post_link(FULL).json()["requeued"] is False

    assert notified(api, first["id"]) == LONG_AGO
