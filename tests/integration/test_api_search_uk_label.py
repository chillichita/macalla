"""The Ukrainian source label of a summary is not part of what the search looks through."""

import pytest

from integration.test_api_search_words import got, listing

# Each label with a query for a word that only the label holds.
IN_LABEL = [
    ("За мовленням: ", "мовлення"),
    ("За описом: ", "описом"),
    ("За мовленням і описом: ", "мовлення"),
    ("За мовленням і описом: ", "описом"),
]
LABELS = list(dict.fromkeys(label for label, _ in IN_LABEL))
TEXT = "як зварити борщ."


@pytest.mark.parametrize("label,q", IN_LABEL)
def test_search_does_not_find_a_video_by_the_ukrainian_label(api, label, q):
    api.seed_video(ai_summary=label + TEXT)

    assert got(listing(api, q)) == []


@pytest.mark.parametrize("label", LABELS)
def test_search_shows_the_text_found_after_a_ukrainian_label_without_the_label(api, label):
    v = api.seed_video(ai_summary=label + TEXT)

    body = listing(api, "борщ")

    assert got(body) == [v]
    assert body["items"][0]["match"] == {"field": "summary", "text": TEXT}


def test_search_finds_the_label_words_inside_the_summary_text(api):
    v = api.seed_video(ai_summary="За описом: вправи, щоб мовлення стало чистішим.")

    assert got(listing(api, "мовлення")) == [v]


def test_search_ukrainian_label_does_not_complete_a_query_of_several_words(api):
    api.seed_video(ai_summary="За мовленням: " + TEXT)

    body = listing(api, "борщ мовлення")

    # Only one of the two words is really there.
    assert body["partial"] is True


def test_search_note_match_is_not_outranked_by_a_ukrainian_label(api):
    noted = api.seed_video(user_note="тренувати мовлення")
    api.seed_video(ai_summary="За мовленням: " + TEXT)

    assert got(listing(api, "мовлення")) == [noted]
