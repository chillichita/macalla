"""The source label of a summary is not part of what the search looks through."""

import pytest

from integration.test_api_search_words import got, listing

LABELS = ["По речи: ", "По описанию: ", "По речи и описанию: "]


@pytest.mark.parametrize("label", LABELS)
@pytest.mark.parametrize("q", ["речь", "описание"])
def test_search_does_not_find_a_video_by_the_source_label(api, label, q):
    api.seed_video(ai_summary=label + "как сварить борщ.")

    assert got(listing(api, q)) == []


@pytest.mark.parametrize("label", LABELS)
def test_search_finds_the_text_after_the_label_and_shows_it_without_the_label(api, label):
    v = api.seed_video(ai_summary=label + "как сварить борщ.")

    body = listing(api, "борщ")

    assert got(body) == [v]
    assert body["items"][0]["match"] == {"field": "summary", "text": "как сварить борщ."}


def test_search_finds_these_words_inside_the_summary_text(api):
    v = api.seed_video(ai_summary="По речи: упражнения, чтобы речь стала чище.")

    assert got(listing(api, "речь")) == [v]


def test_search_label_does_not_complete_a_query_of_several_words(api):
    api.seed_video(ai_summary="По речи: как сварить борщ.")

    body = listing(api, "борщ речь")

    # Only one of the two words is really there.
    assert body["partial"] is True


def test_search_note_match_is_not_outranked_by_a_label(api):
    noted = api.seed_video(user_note="тренировать речь")
    api.seed_video(ai_summary="По речи: как сварить борщ.")

    assert got(listing(api, "речь")) == [noted]
