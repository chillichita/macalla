"""The short title from the model in video answers and in search."""

from datetime import timedelta

import pytest
from api_support import TG_A, TG_B

from integration.test_api_search_words import NOW, got, listing


def test_get_video_returns_the_ai_title(api):
    v = api.seed_video(title="#soup", ai_title="Homemade soup")

    body = api.request("GET", f"/api/videos/{v}").json()

    assert (body["title"], body["ai_title"]) == ("#soup", "Homemade soup")


def test_get_video_without_ai_title_returns_null(api):
    v = api.seed_video()

    body = api.request("GET", f"/api/videos/{v}").json()

    assert "ai_title" in body and body["ai_title"] is None


def test_list_videos_returns_the_ai_title_of_each_item(api):
    api.seed_video(ai_title="Homemade soup")

    (item,) = listing(api)["items"]

    assert item["ai_title"] == "Homemade soup"


def test_search_finds_a_video_by_ai_title_and_reports_a_title_match(api):
    v = api.seed_video(title="#fyp", ai_title="Рецепт Борща")
    api.seed_video(ai_title="Прогулка по лесу")

    body = listing(api, "БОРЩА")

    assert got(body) == [v] and body["total"] == 1
    assert body["items"][0]["match"]["field"] == "title"


def test_search_ai_title_match_is_limited_to_the_current_user(api):
    mine = api.seed_video(TG_A, ai_title="pineapple pie")
    api.seed_video(TG_B, ai_title="pineapple secret")

    body = listing(api, "pineapple")

    assert got(body) == [mine] and body["total"] == 1


@pytest.mark.parametrize(
    "stored,q",
    [("модная стрижка", "стрижку"), ("Ёлка во дворе", "елка"), ("м’яч", "м'яч")],
    ids=["ending", "yo", "apostrophe"],
)
def test_search_ai_title_uses_the_same_word_rules_as_the_title(api, stored, q):
    v = api.seed_video(ai_title=stored)
    api.seed_video(ai_title="прогулка по лесу")

    body = listing(api, q)

    assert got(body) == [v] and body["items"][0]["match"]["field"] == "title"


def test_search_words_may_be_split_between_title_and_ai_title(api):
    both = api.seed_video(title="alpha", ai_title="bravo")
    api.seed_video(title="alpha")

    body = listing(api, "alpha bravo")

    assert got(body) == [both] and body["partial"] is False


def test_search_video_matching_title_and_ai_title_is_listed_once(api):
    v = api.seed_video(title="alpha", ai_title="alpha")

    body = listing(api, "alpha")

    assert got(body) == [v] and body["total"] == 1


@pytest.mark.parametrize("column", ["author", "ai_summary"])
def test_search_ai_title_match_ranks_above_a_newer_match_in_a_later_field(api, column):
    by_title = api.seed_video(ai_title="alpha", created_at=NOW)
    later = api.seed_video(**{column: "alpha"}, created_at=NOW + timedelta(days=1))

    assert got(listing(api, "alpha")) == [by_title, later]
