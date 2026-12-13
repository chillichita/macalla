"""POST /api/links with Instagram links: stored source, one row per post and user, VideoOut.source."""

import hashlib

import pytest
from api_support import FULL, TG_A, TG_B

CODE = "DAbc_12-xY9"
REEL = f"https://www.instagram.com/reel/{CODE}/"
SHARE = "https://www.instagram.com/share/reel/BAbcdef123"
HASH = hashlib.sha256(f"instagram:{CODE}".encode()).hexdigest()


def stored(api, vid):
    return tuple(api.sql("select source, url, url_hash from videos where id=:i", i=vid)[0])


def test_post_instagram_link_stores_source_url_hash_and_enqueues(api):
    r = api.post_link(REEL + "?igsh=abc")

    assert r.status_code == 201
    assert stored(api, r.json()["id"]) == ("instagram", REEL, HASH)
    assert api.queue.video_ids() == [r.json()["id"]]


@pytest.mark.parametrize("variant", [
    f"https://www.instagram.com/p/{CODE}/",
    f"https://m.instagram.com/reels/{CODE}/",
    f"https://instagram.com/alice/reel/{CODE}/?utm_source=x",
    f"https://instagr.am/tv/{CODE}/",
])
def test_post_same_instagram_post_in_another_form_is_duplicate_keeping_first_url(api, variant):
    first = api.post_link(REEL).json()

    r = api.post_link(variant)

    assert r.status_code == 200 and r.json()["id"] == first["id"] and r.json()["duplicate"] is True
    assert api.count("videos") == 1
    assert stored(api, first["id"])[1] == REEL


def test_post_share_link_after_direct_link_is_duplicate(api):
    api.resolver.mapping[SHARE] = REEL + "?igsh=1"
    first = api.post_link(REEL).json()

    r = api.post_link(SHARE)

    assert r.json()["id"] == first["id"] and r.json()["duplicate"] is True
    assert api.resolver.calls == [SHARE]


def test_post_same_instagram_link_by_two_users_creates_a_row_for_each(api):
    a = api.post_link(REEL, tg=TG_A)
    b = api.post_link(REEL, tg=TG_B)

    assert (a.status_code, b.status_code) == (201, 201)
    assert b.json()["duplicate"] is False
    assert api.count("videos", "url_hash=:h", h=HASH) == 2
    assert api.count("videos", "user_id=:u", u=api.user_id(TG_B)) == 1


@pytest.mark.parametrize("url,claimed", [(REEL, "tiktok"), (FULL, "youtube")])
def test_post_extra_source_field_is_ignored_and_source_comes_from_url(api, url, claimed):
    r = api.post_link(body={"url": url, "source": claimed})

    assert r.status_code == 201
    assert stored(api, r.json()["id"])[0] == ("instagram" if url == REEL else "tiktok")


def test_post_instagram_stories_link_is_invalid_url_and_creates_nothing(api):
    r = api.post_link("https://www.instagram.com/stories/alice/123456789/")

    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_url"
    assert api.count("videos") == 0


@pytest.mark.parametrize("url,source", [(REEL, "instagram"), (FULL, "tiktok")])
def test_get_video_exposes_source(api, url, source):
    vid = api.post_link(url).json()["id"]

    assert api.request("GET", f"/api/videos/{vid}").json()["source"] == source
