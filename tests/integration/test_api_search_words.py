"""Search by words in GET /api/videos: matching, order, partial answers, where a word was found and matched tags."""

from datetime import datetime, timedelta, timezone

import pytest
from api_support import TG_A, TG_B

NOW = datetime(2025, 1, 1, tzinfo=timezone.utc)
# Pairs of the field named in the answer and the column that holds it; tags are not a column.
FIELDS = [
    ("title", "title"), ("author", "author"), ("tag", None), ("summary", "ai_summary"), ("note", "user_note"),
    ("transcript", "transcript"),
]
APOSTROPHES = ["'", "’", "ʼ"]


def listing(api, q=None, tg=TG_A, **params) -> dict:
    if q is not None:
        params["q"] = q
    r = api.request("GET", "/api/videos", params=params, tg=tg)
    assert r.status_code == 200, r.text
    return r.json()


def got(body) -> list[int]:
    return [i["id"] for i in body["items"]]


def seed(api, column, value, **kw) -> int:
    """Seed a video that holds value in one column, or in a tag when there is no column."""
    if column in (None, "tag"):
        v = api.seed_video(**kw)
        api.seed_tag(v, value)
        return v
    return api.seed_video(**{column: value}, **kw)


def test_search_finds_a_video_that_has_every_word_in_different_fields(api):
    both = api.seed_video(title="alpha", transcript="long bravo talk")
    api.seed_video(title="alpha")

    body = listing(api, "bravo alpha")

    assert got(body) == [both] and body["total"] == 1 and body["partial"] is False


@pytest.mark.parametrize("field,column", FIELDS)
def test_search_finds_a_word_in_every_field(api, field, column):
    v = seed(api, column, "alpha")
    api.seed_video(title="other")

    assert got(listing(api, "ALPHA")) == [v]


def test_search_author_match_is_limited_to_the_current_user(api):
    mine = api.seed_video(author="Chef Alpha")
    api.seed_video(TG_B, author="Chef Alpha")

    body = listing(api, "alpha")

    assert got(body) == [mine] and body["total"] == 1


@pytest.mark.parametrize("separator", [", ", "; ", "! ", "? ", "… ", "   "])
def test_search_splits_the_query_into_words(api, separator):
    v = api.seed_video(title="bravo and alpha")

    assert got(listing(api, f"alpha{separator}bravo")) == [v]


def test_search_ignores_signs_around_a_word(api):
    v = api.seed_video(title="alpha bravo")

    assert got(listing(api, "«alpha» (bravo).")) == [v]


def test_search_query_without_letters_or_digits_finds_nothing(api):
    api.seed_video(transcript="wait... what")

    body = listing(api, "...")

    assert got(body) == [] and body["total"] == 0


@pytest.mark.parametrize(
    "stored,q",
    [("мои волосы после лета", "волосами"), ("уход за волосом", "волосы"), ("модная стрижка", "стрижку"),
     ("паста с сыром", "пасту"), ("острый суп", "супы")],
)
def test_search_finds_other_endings_of_a_word(api, stored, q):
    v = api.seed_video(title=stored)
    api.seed_video(title="прогулка по лесу")

    assert got(listing(api, q)) == [v]


@pytest.mark.parametrize("column", ["author", "tag", "ai_summary", "user_note", "transcript"])
def test_search_cuts_endings_for_every_field(api, column):
    v = seed(api, column, "стрижка")

    assert got(listing(api, "стрижку")) == [v]


@pytest.mark.parametrize("stored,q", [("Ёлка", "елка"), ("елка", "Ёлка")])
@pytest.mark.parametrize("column", ["title", "author", "tag", "ai_summary", "user_note", "transcript"])
def test_search_treats_yo_and_ye_as_one_letter(api, column, stored, q):
    v = seed(api, column, stored.lower() if column == "tag" else stored)

    assert got(listing(api, q)) == [v]


@pytest.mark.parametrize("asked", APOSTROPHES)
@pytest.mark.parametrize("stored", APOSTROPHES)
def test_search_treats_apostrophes_as_one_sign(api, stored, asked):
    v = api.seed_video(title=f"м{stored}яч")

    assert got(listing(api, f"м{asked}яч")) == [v]


@pytest.mark.parametrize("column", ["author", "tag", "ai_summary", "user_note", "transcript"])
def test_search_treats_apostrophes_as_one_sign_in_every_field(api, column):
    v = seed(api, column, "м’яч")

    assert got(listing(api, "м'яч")) == [v]


def test_search_ignores_service_words(api):
    v = api.seed_video(title="Борщ")
    api.seed_video(title="видео про кота")

    body = listing(api, "Найди мне видео про борщ")

    assert got(body) == [v] and body["partial"] is False


def test_search_of_a_service_word_alone_searches_it(api):
    v = api.seed_video(title="видео про кота")
    api.seed_video(title="Борщ")

    assert got(listing(api, "видео")) == [v]


def test_search_wildcard_characters_in_several_words_are_literal(api):
    v = api.seed_video(title="a_b is 100% sure")
    api.seed_video(title="axb is 1000 sure")

    body = listing(api, "100% a_b")

    assert got(body) == [v] and body["partial"] is False


def test_search_hash_query_is_not_split_into_words(api):
    v = api.seed_video(title="see #alpha bravo")
    api.seed_video(title="bravo #alpha")

    body = listing(api, "#alpha bravo")

    assert got(body) == [v] and body["partial"] is False


def test_search_hash_query_does_not_cut_endings(api):
    seed(api, "tag", "паста")

    assert got(listing(api, "#пасту")) == []


@pytest.mark.parametrize("q", ["#self_awareness", "#self-awareness", "#self awareness"])
def test_search_hash_query_finds_a_tag_with_a_hyphen(api, q):
    seed(api, "tag", "self-awareness")

    assert len(got(listing(api, q))) == 1


def test_search_hash_query_with_many_words_is_not_truncated(api):
    q = "#" + " ".join(f"w{i}x" for i in range(12))
    v = api.seed_video(title=q)

    body = listing(api, q)

    assert got(body) == [v] and body["truncated"] is False


def test_search_ignores_a_word_found_only_in_a_removed_tag(api):
    full = api.seed_video(title="alpha bravo")
    half = api.seed_video(title="alpha")
    api.seed_tag(half, "bravo", origin="ai", removed=True)

    assert got(listing(api, "alpha bravo")) == [full]


def test_search_finds_videos_of_every_status(api):
    ids = [api.seed_video(status=s, title="alpha") for s in ("pending", "processing", "done", "error")]

    assert sorted(got(listing(api, "alpha"))) == sorted(ids)


def test_search_orders_by_the_best_field_before_the_date(api):
    # The better the field, the older the video, so that the date cannot produce this order.
    ids = [seed(api, column, "alpha", created_at=NOW + timedelta(days=n)) for n, (_, column) in enumerate(FIELDS)]

    body = listing(api, "alpha")

    # A summary and a note share one weight, so the newer of the two comes first.
    order = [0, 1, 2, 4, 3, 5]
    assert got(body) == [ids[i] for i in order]
    assert [i["match"]["field"] for i in body["items"]] == [FIELDS[i][0] for i in order]


def test_search_orders_videos_of_one_field_newest_first(api):
    old = api.seed_video(transcript="alpha", created_at=NOW - timedelta(days=2))
    new = api.seed_video(transcript="alpha", created_at=NOW)
    mid = api.seed_video(transcript="alpha", created_at=NOW - timedelta(days=1))

    assert got(listing(api, "alpha")) == [new, mid, old]


@pytest.mark.parametrize("q", ["alpha bravo", "bravo alpha"])
def test_search_places_a_video_by_the_best_field_among_all_words(api, q):
    mixed = api.seed_video(title="alpha", transcript="bravo", created_at=NOW - timedelta(days=1))
    authored = api.seed_video(author="alpha bravo", created_at=NOW)

    body = listing(api, q)

    assert got(body) == [mixed, authored]
    assert [i["match"]["field"] for i in body["items"]] == ["title", "author"]


def test_search_pages_keep_the_order_and_the_total(api):
    first = api.seed_video(title="alpha", created_at=NOW - timedelta(days=2))
    second = api.seed_video(transcript="alpha", created_at=NOW)

    pages = [listing(api, "alpha", limit=1, offset=n) for n in (0, 1)]

    assert [got(p) for p in pages] == [[first], [second]] and [p["total"] for p in pages] == [2, 2]


def test_search_offset_past_the_full_matches_does_not_become_partial(api):
    api.seed_video(title="alpha bravo")
    api.seed_video(title="alpha")

    body = listing(api, "alpha bravo", offset=5)

    assert got(body) == [] and body["total"] == 1 and body["partial"] is False


def test_search_without_all_words_together_returns_videos_with_some_of_them(api):
    two = api.seed_video(transcript="alpha bravo", created_at=NOW - timedelta(days=1))
    one = api.seed_video(title="alpha", created_at=NOW)
    api.seed_video(title="unrelated")

    body = listing(api, "alpha bravo charlie")

    assert body["partial"] is True and got(body) == [two, one] and body["total"] == 2


def test_search_words_split_between_two_videos_is_partial(api):
    a = api.seed_video(title="alpha", created_at=NOW - timedelta(days=1))
    b = api.seed_video(title="bravo", created_at=NOW)

    body = listing(api, "alpha bravo")

    assert body["partial"] is True and got(body) == [b, a]


def test_search_partial_orders_equal_word_counts_by_field_then_newest(api):
    old_text = api.seed_video(transcript="alpha", created_at=NOW - timedelta(days=2))
    titled = api.seed_video(title="bravo", created_at=NOW - timedelta(days=3))
    new_text = api.seed_video(transcript="charlie", created_at=NOW)

    body = listing(api, "alpha bravo charlie")

    assert got(body) == [titled, new_text, old_text]


def test_search_partial_match_names_the_best_field(api):
    api.seed_video(title="alpha", transcript="bravo")

    body = listing(api, "alpha bravo charlie")

    assert body["items"][0]["match"] == {"field": "title", "text": None}


def test_search_partial_pages_keep_the_total(api):
    a = api.seed_video(title="alpha", created_at=NOW - timedelta(days=1))
    api.seed_video(title="bravo", created_at=NOW)

    body = listing(api, "alpha bravo", limit=1, offset=1)

    assert got(body) == [a] and body["total"] == 2 and body["partial"] is True


def test_search_single_word_without_matches_is_not_partial(api):
    api.seed_video(title="alpha")

    body = listing(api, "zulu")

    assert got(body) == [] and body["total"] == 0 and body["partial"] is False


def test_search_one_significant_word_beside_service_words_is_not_partial(api):
    api.seed_video(title="видео")

    body = listing(api, "найди видео zulu")

    assert got(body) == [] and body["partial"] is False


def test_search_full_match_of_another_user_neither_shows_nor_prevents_partial(api):
    mine = api.seed_video(TG_A, title="alpha")
    api.seed_video(TG_B, title="alpha bravo")
    api.seed_video(TG_B, title="bravo")

    body = listing(api, "alpha bravo")

    assert got(body) == [mine] and body["total"] == 1 and body["partial"] is True


def test_search_partial_respects_the_status_filter(api):
    done = api.seed_video(status="done", title="alpha")
    api.seed_video(status="error", title="bravo")

    body = listing(api, "alpha bravo", status="done")

    assert got(body) == [done] and body["total"] == 1 and body["partial"] is True


def test_search_partial_respects_the_tag_filter(api):
    wanted = api.seed_video(title="alpha")
    api.seed_tag(wanted, "wanted")
    api.seed_video(title="bravo")

    body = listing(api, "alpha bravo", tag="wanted")

    assert got(body) == [wanted] and body["partial"] is True


def test_search_above_ten_words_uses_the_first_ten_and_says_so(api):
    words = [f"w{i}x" for i in range(11)]
    v = api.seed_video(title=" ".join(words[:10]))
    api.seed_video(title=words[10])

    body = listing(api, " ".join(words))

    assert got(body) == [v] and body["truncated"] is True and body["partial"] is False


def test_search_of_ten_words_is_not_truncated(api):
    words = [f"w{i}x" for i in range(10)]
    api.seed_video(title=" ".join(words))

    assert listing(api, " ".join(words))["truncated"] is False


def test_search_title_match_has_no_text(api):
    api.seed_video(title="alpha soup")

    assert listing(api, "alpha")["items"][0]["match"] == {"field": "title", "text": None}


@pytest.mark.parametrize(
    "field,column,value",
    [("author", "author", "Chef Alpha"), ("tag", "tag", "alpha soup"), ("summary", "ai_summary", "About Alpha soup"),
     ("note", "user_note", "Cook Alpha soon"), ("transcript", "transcript", "Today Alpha again")],
)
def test_search_match_names_the_field_and_its_short_text(api, field, column, value):
    seed(api, column, value)

    assert listing(api, "alpha")["items"][0]["match"] == {"field": field, "text": value}


def snippet(api, column, value, q="needle") -> str:
    seed(api, column, value)
    (item,) = listing(api, q)["items"]
    text = item["match"]["text"]
    assert len(text) <= 80 and "\n" not in text and "\r" not in text, repr(text)
    return text


@pytest.mark.parametrize("column", ["ai_summary", "user_note", "transcript"])
def test_search_snippet_of_a_long_text_is_cut_on_both_sides(api, column):
    value = "filler " * 40 + "needle " + "tail " * 40

    text = snippet(api, column, value)

    assert text.startswith("…") and text.endswith("…") and "needle" in text
    assert text.strip("…").strip() in value


def test_search_snippet_with_the_word_at_the_start_is_cut_only_at_the_end(api):
    text = snippet(api, "transcript", "needle " + "tail " * 40)

    assert text.startswith("needle") and text.endswith("…")


def test_search_snippet_with_the_word_at_the_end_is_cut_only_at_the_start(api):
    text = snippet(api, "transcript", "filler " * 40 + "needle")

    assert text.startswith("…") and text.endswith("needle")


def test_search_snippet_of_exactly_80_characters_is_not_cut(api):
    value = "needle " + "a" * 73

    assert snippet(api, "transcript", value) == value


def test_search_snippet_of_81_characters_is_cut(api):
    text = snippet(api, "transcript", "needle " + "a" * 74)

    assert text.startswith("needle") and text.endswith("…")


@pytest.mark.parametrize("column", ["ai_summary", "user_note", "transcript"])
def test_search_snippet_is_a_single_line(api, column):
    text = snippet(api, column, "first line\nneedle second\r\nthird")

    assert "needle second" in text and "…" not in text


def test_search_snippet_finds_a_word_written_with_yo(api):
    text = snippet(api, "transcript", "filler " * 40 + "Ёжик " + "tail " * 40, q="ежик")

    assert "ежик" in text.lower().replace("ё", "е")


def test_search_snippet_finds_a_word_by_its_other_ending(api):
    text = snippet(api, "ai_summary", "слово " * 40 + "волосы " + "текст " * 40, q="волосами")

    assert "волосы" in text


def test_search_list_keeps_the_transcript_null(api):
    api.seed_video(transcript="alpha talk")

    (item,) = listing(api, "alpha")["items"]

    assert item["transcript"] is None and item["match"]["field"] == "transcript"


@pytest.mark.parametrize("params", [{}, {"tag": "alpha"}, {"status": "done"}], ids=["all", "tag", "status"])
def test_list_without_a_query_has_no_search_fields(api, params):
    v = api.seed_video(title="alpha")
    api.seed_tag(v, "alpha")

    body = listing(api, **params)

    assert body["items"][0]["match"] is None
    assert (body["partial"], body["truncated"], body["tags"]) == (False, False, [])


def tagged(api, n, *names, tg=TG_A, **cols) -> list[int]:
    ids = [api.seed_video(tg, **cols) for _ in range(n)]
    for v in ids:
        for name in names:
            api.seed_tag(v, name)
    return ids


def test_search_tags_count_every_video_with_the_tag(api):
    tagged(api, 2, "alpha soup", title="bravo")
    tagged(api, 1, "alpha soup", status="error")

    body = listing(api, "bravo alpha", status="done", limit=1)

    assert body["tags"] == [{"name": "alpha soup", "count": 3}]


def test_search_tags_are_the_three_most_used_then_by_name(api):
    for name, n in (("alpha-d", 1), ("alpha-c", 2), ("alpha-b", 2), ("alpha-a", 4)):
        tagged(api, n, name)

    body = listing(api, "alpha")

    assert body["tags"] == [
        {"name": "alpha-a", "count": 4}, {"name": "alpha-b", "count": 2}, {"name": "alpha-c", "count": 2},
    ]


def test_search_tags_include_a_tag_for_any_word_of_the_query(api):
    tagged(api, 2, "alpha")
    tagged(api, 1, "bravo")
    tagged(api, 1, "other")

    body = listing(api, "alpha bravo")

    assert body["tags"] == [{"name": "alpha", "count": 2}, {"name": "bravo", "count": 1}]


def test_search_tags_treat_yo_and_ye_as_one_letter(api):
    tagged(api, 1, "ёлка")

    assert listing(api, "елка")["tags"] == [{"name": "ёлка", "count": 1}]


def test_search_tags_do_not_count_removed_links(api):
    tagged(api, 1, "alpha")
    gone = api.seed_video()
    api.seed_tag(gone, "alpha", origin="ai", removed=True)
    api.seed_tag(gone, "alpha-gone", origin="ai", removed=True)

    assert listing(api, "alpha")["tags"] == [{"name": "alpha", "count": 1}]


def test_search_tags_without_videos_are_not_listed(api):
    api.seed_video(title="alpha")
    api.sql("insert into tags(user_id,name) values (:u,'alpha-orphan')", u=api.user_id(TG_A))

    assert listing(api, "alpha")["tags"] == []


def test_search_tags_are_limited_to_the_current_user(api):
    tagged(api, 1, "alpha")
    tagged(api, 3, "alpha", "alpha-secret", tg=TG_B)

    assert listing(api, "alpha")["tags"] == [{"name": "alpha", "count": 1}]


def test_search_tags_are_empty_when_no_tag_has_a_word(api):
    v = api.seed_video(title="alpha")
    api.seed_tag(v, "other")

    assert listing(api, "alpha")["tags"] == []


def test_search_hash_query_of_a_two_word_tag_names_the_tag_it_matched(api):
    tagged(api, 1, "два слова")

    body = listing(api, "#два_слова")

    assert body["items"][0]["match"] == {"field": "tag", "text": "два слова"}
    assert body["tags"] == [{"name": "два слова", "count": 1}]


def test_search_stops_counting_at_the_cap_and_says_so(api, monkeypatch):
    monkeypatch.setattr("app.api.search.COUNT_CAP", 2)
    ids = [api.seed_video(title="alpha") for _ in range(3)]

    body = listing(api, "alpha")

    assert body["total"] == 2 and body["capped"] is True and sorted(got(body)) == sorted(ids)


def test_search_with_as_many_videos_as_the_cap_is_not_capped(api, monkeypatch):
    monkeypatch.setattr("app.api.search.COUNT_CAP", 2)
    for _ in range(2):
        api.seed_video(title="alpha")

    body = listing(api, "alpha")

    assert body["total"] == 2 and body["capped"] is False


@pytest.mark.parametrize("q", ["15", "iphone 15", "iphone-15", "#iphone-15"])
def test_search_finds_a_number_written_after_a_hyphen(api, q):
    v = api.seed_video(transcript="новый iphone-15 вышел")

    body = listing(api, q)

    assert got(body) == [v] and body["items"][0]["match"]["field"] == "transcript"


def test_search_reads_a_backslash_as_a_word_break(api):
    v = api.seed_video(transcript="path a\\b here")

    assert got(listing(api, "a\\b")) == [v]
