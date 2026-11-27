"""Step 1.5-B: videos.notified_at, schema and endpoint checks (N1, N6) that need no database."""
import pytest

from api_support import TG_A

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
