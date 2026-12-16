"""Search by title and tags, photo-post links, and migration 0005."""

import pytest
from alembic import command
from api_support import FULL, SHORT, TG_A, TG_B, VIDEO_ID
from sqlalchemy import text

from integration.test_api_videos import ids, patch_tags, search

PHOTO_ID = "7300000000000000002"
PHOTO = f"https://www.tiktok.com/@alice/photo/{PHOTO_ID}"


def tagged(api, name, *, tg=TG_A, origin="user", removed=False, **cols):
    v = api.seed_video(tg, **cols)
    api.seed_tag(v, name, origin=origin, removed=removed)
    return v


def listing(api, **params):
    r = api.request("GET", "/api/videos", params=params)
    assert r.status_code == 200, r.text
    return r


# Title


def test_search_finds_word_from_title_ignoring_case(api):
    v = api.seed_video(title="Рецепт Борща")
    api.seed_video(title="Прогулка по лесу")

    assert search(api, "БОРЩА") == [v]


def test_search_title_match_is_limited_to_current_user(api):
    mine = api.seed_video(TG_A, title="pineapple pie")
    api.seed_video(TG_B, title="pineapple secret")

    r = listing(api, q="pineapple")

    assert ids(r) == [mine] and r.json()["total"] == 1


@pytest.mark.parametrize("match,decoy,q", [
    ("sale 100% off", "sale 200 off", "100%"),
    ("snake a_b", "snake axb", "a_b"),
])
def test_search_title_wildcard_characters_are_literal(api, match, decoy, q):
    v = api.seed_video(title=match)
    api.seed_video(title=decoy)

    assert search(api, q) == [v]


# Tags


@pytest.mark.parametrize("origin", ["ai", "user"])
def test_search_finds_video_by_tag_of_either_origin(api, origin):
    v = tagged(api, "рецепт", origin=origin)
    tagged(api, "спорт", origin=origin)

    assert search(api, "рецепт") == [v]


def test_search_finds_video_by_part_of_tag_name_ignoring_case(api):
    v = tagged(api, "рецепты")
    tagged(api, "спорт")

    assert search(api, "ЦЕПТ") == [v]


def test_search_skips_removed_tag_link(api):
    active = tagged(api, "суп", origin="ai")
    tagged(api, "суп", origin="ai", removed=True)

    r = listing(api, q="суп")

    assert ids(r) == [active] and r.json()["total"] == 1


@pytest.mark.parametrize("origin", ["ai", "user"])
def test_search_no_longer_finds_video_after_tag_is_removed_through_api(api, origin):
    v = tagged(api, "суп", origin=origin)
    assert search(api, "суп") == [v]

    assert patch_tags(api, v, remove=["суп"]).status_code == 200

    assert search(api, "суп") == []


def test_search_tag_match_is_limited_to_current_user(api):
    mine = tagged(api, "секрет", tg=TG_A)
    tagged(api, "секрет", tg=TG_B)

    r = listing(api, q="секрет")

    assert ids(r) == [mine] and r.json()["total"] == 1


def test_search_ignores_tag_row_owned_by_another_user_even_if_linked(api):
    control = tagged(api, "чужой-контроль")
    victim = api.seed_video(TG_A)
    foreign_tag = api.sql(
        "insert into tags(user_id,name) values (:u,'чужой') returning id", u=api.user_id(TG_B)
    )[0][0]
    api.sql("insert into video_tags(video_id,tag_id,origin) values (:v,:t,'user')", v=victim, t=foreign_tag)

    assert search(api, "чужой") == [control]


def test_search_video_matching_text_and_several_tags_is_listed_once(api):
    v = tagged(api, "кот", transcript="кот на окне")
    api.seed_tag(v, "котик", origin="ai")

    r = listing(api, q="кот")

    assert ids(r) == [v] and r.json()["total"] == 1


def test_search_total_counts_title_and_tag_matches_beyond_the_page(api):
    by_title = api.seed_video(title="суп дня")
    by_tag = tagged(api, "суп")
    tagged(api, "спорт")

    page = listing(api, q="суп", limit=1)
    full = listing(api, q="суп")

    assert page.json()["total"] == 2 and len(page.json()["items"]) == 1
    assert sorted(ids(full)) == sorted([by_title, by_tag])


def test_search_combined_with_tag_filter_requires_both(api):
    by_tag = tagged(api, "суп")
    api.seed_tag(by_tag, "wanted")
    by_text = tagged(api, "wanted", transcript="суп")
    tagged(api, "суп")
    tagged(api, "wanted")

    r = listing(api, q="суп", tag="wanted")

    assert sorted(ids(r)) == sorted([by_tag, by_text]) and r.json()["total"] == 2


def test_search_combined_with_status_filter_applies_to_tag_and_text_matches(api):
    done_tag = tagged(api, "суп", status="done")
    done_title = api.seed_video(status="done", title="суп")
    tagged(api, "суп", status="error")
    api.seed_video(status="error", title="суп")

    r = listing(api, q="суп", status="done")

    assert sorted(ids(r)) == sorted([done_tag, done_title]) and r.json()["total"] == 2


@pytest.mark.parametrize("match,decoy,q", [
    ("a_b", "axb", "a_b"),
    ("50%", "500", "50%"),
    ("a\\b", "ab", "\\"),
    ("два_слова", "два слова", "два_слова"),
    ("c#", "c", "c#"),
])
def test_search_without_leading_hash_matches_tag_name_literally(api, match, decoy, q):
    v = tagged(api, match)
    tagged(api, decoy)

    assert search(api, q) == [v]


# Tags, query starting with "#"


@pytest.mark.parametrize("name,q", [
    ("рецепт", "#рецепт"),
    ("рецепт", "##рецепт"),
    ("рецепты", "#цепт"),
    ("рецепт", "#РЕЦЕПТ"),
    ("два слова", "#два_слова"),
    ("два слова", "#два слова"),
    ("два_слова", "#два слова"),
    ("a_b", "#a_b"),
    ("a_b", "#a b"),
    ("a b", "#a_b"),
    ("c#", "#c#"),
    ("рецепт", "# рецепт "),
])
def test_search_hash_query_finds_tag(api, name, q):
    v = tagged(api, name)
    tagged(api, "другое")

    assert search(api, q) == [v]


@pytest.mark.parametrize("match,decoy,q", [
    ("a_b", "axb", "#a_b"),
    ("два слова", "дваxслова", "#два_слова"),
    ("a b", "axb", "#a b"),
    ("50%", "500", "#50%"),
    ("a\\b", "ab", "#a\\b"),
])
def test_search_hash_query_keeps_wildcard_characters_literal_for_tags(api, match, decoy, q):
    v = tagged(api, match)
    tagged(api, decoy)

    assert search(api, q) == [v]


@pytest.mark.parametrize("q", ["#", "##", "# "])
def test_search_with_only_hashes_finds_nothing(api, q):
    tagged(api, "рецепт")
    tagged(api, "c##")
    tagged(api, "два слова")
    api.seed_video(transcript="пункт ## пять")

    r = listing(api, q=q)

    assert ids(r) == [] and r.json()["total"] == 0


@pytest.mark.parametrize("field", ["title", "transcript", "ai_summary", "user_note"])
def test_search_hash_query_finds_its_words_in_a_row_in_text_fields(api, field):
    # The search vector keeps words only, so "#" and "_" in the text do not tell these apart.
    found = [api.seed_video(**{field: text}) for text in ("смотри #два_слова тут", "смотри два слова тут")]
    api.seed_video(**{field: "слова два тут"})
    api.seed_video(**{field: "два словами"})

    assert sorted(search(api, "#два_слова")) == sorted(found)


def test_search_hash_query_skips_removed_tag_link(api):
    active = tagged(api, "суп", origin="ai")
    tagged(api, "суп", origin="ai", removed=True)

    assert search(api, "#суп") == [active]


def test_search_hash_query_is_limited_to_current_user(api):
    mine = tagged(api, "секрет", tg=TG_A)
    tagged(api, "секрет", tg=TG_B)

    r = listing(api, q="#секрет")

    assert ids(r) == [mine] and r.json()["total"] == 1


# Photo posts through POST /api/links


@pytest.mark.parametrize("url", [
    PHOTO,
    PHOTO + "?_r=1",
    f"https://m.tiktok.com/@alice/photo/{PHOTO_ID}",
    f"https://www.tiktok.com/@/photo/{PHOTO_ID}",
])
def test_post_direct_photo_link_is_422_photo_unsupported_and_creates_nothing(api, url):
    r = api.post_link(url)

    assert r.status_code == 422 and r.json()["detail"]["code"] == "photo_unsupported"
    assert api.count("videos") == 0 and api.queue.jobs == []
    assert api.resolver.calls == []


@pytest.mark.parametrize("final", [PHOTO, f"https://www.tiktok.com/@/photo/{PHOTO_ID}?_r=1"])
def test_post_short_link_resolving_to_photo_is_422_photo_unsupported_and_creates_nothing(api, final):
    api.resolver.mapping[SHORT] = final

    r = api.post_link(SHORT)

    assert r.status_code == 422 and r.json()["detail"]["code"] == "photo_unsupported"
    assert api.count("videos") == 0 and api.queue.jobs == []


def test_post_photo_link_error_body_has_only_code_and_message_and_echoes_nothing(api):
    r = api.post_link(PHOTO)

    detail = r.json()["detail"]
    assert set(detail) == {"code", "message"} and detail["code"] == "photo_unsupported" and detail["message"]
    assert "alice" not in r.text and PHOTO_ID not in r.text and "tiktok.com" not in r.text


def test_post_photo_link_with_id_of_a_stored_video_leaves_that_row_alone(api):
    vid = api.post_link(FULL).json()["id"]
    api.sql("update videos set status='error', error_reason='boom' where id=:i", i=vid)

    r = api.post_link(f"https://www.tiktok.com/@alice/photo/{VIDEO_ID}")

    assert r.status_code == 422 and r.json()["detail"]["code"] == "photo_unsupported"
    assert api.video_row(vid)[:2] == ("error", "boom")
    assert api.count("videos") == 1 and api.queue.video_ids() == [vid]


# Migration 0005


def index_def(engine) -> str:
    with engine.connect() as c:
        return c.execute(
            text("select indexdef from pg_indexes where indexname = 'ix_videos_search_trgm'")
        ).scalar_one()


def test_migration_0005_adds_title_to_the_search_index_and_downgrade_restores_the_old_one(cfg, engine):
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0004")
        old = index_def(engine)
        command.upgrade(cfg, "0005")
        new = index_def(engine)
        command.downgrade(cfg, "0004")
        restored = index_def(engine)
        command.upgrade(cfg, "0005")
        again = index_def(engine)
    finally:
        command.upgrade(cfg, "head")

    assert "title" not in old and "title" in new
    assert "using gin" in new.lower() and "gin_trgm_ops" in new
    assert restored == old
    assert again == new
