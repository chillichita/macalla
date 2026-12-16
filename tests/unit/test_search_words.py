"""Word rules shared by the search: splitting a query, service words, the word limit and cutting endings."""

import pytest

SERVICE = [
    "найди", "найти", "знайди", "знайти", "покажи", "видео", "відео", "ролик", "мне", "мені", "про", "о", "об", "за",
    "то", "как", "як", "где", "де", "что", "що",
]


def words(q: str) -> list[str]:
    from app.shared.search import query_words

    return query_words(q)[0]


def stem(word: str) -> str:
    from app.shared.search import stem as cut

    return cut(word)


def test_query_words_drops_service_words_and_keeps_endings():
    from app.shared.search import query_words

    result = query_words("Найди мне видео про то, как варить красный борщ")

    assert result == (["варить", "красный", "борщ"], False)


@pytest.mark.parametrize("word", SERVICE)
def test_query_words_service_word_next_to_another_word_is_dropped(word):
    assert words(f"{word} борщ") == ["борщ"]


@pytest.mark.parametrize("q", ["НАЙДИ борщ", "найди: борщ", "(Видео) борщ", "«про» борщ"])
def test_query_words_service_word_is_recognised_despite_case_and_edge_signs(q):
    assert words(q) == ["борщ"]


@pytest.mark.parametrize("q,expected", [("видео", ["видео"]), ("найди видео", ["найди", "видео"])])
def test_query_words_only_service_words_are_all_kept(q, expected):
    from app.shared.search import query_words

    assert query_words(q) == (expected, False)


@pytest.mark.parametrize("word", ["обед", "заказ", "проект", "видеокамера", "какао", "где-то", "ролики"])
def test_query_words_word_that_only_contains_a_service_word_is_kept(word):
    assert words(f"{word} борщ") == [word, "борщ"]


@pytest.mark.parametrize(
    "q,expected",
    [("БОРЩ Python", ["борщ", "python"]), ("Ёжик ёлка", ["ежик", "елка"]),
     ("м\u2019яч м\u02bcята", ["м'яч", "м'ята"])],
    ids=["case", "yo", "apostrophes"],
)
def test_query_words_normalizes_case_yo_and_apostrophes(q, expected):
    assert words(q) == expected


@pytest.mark.parametrize("separator", [" ", "   ", "\n", "\t", ",", ";", "!", "?", "\u2026", ", ", "?!"])
def test_query_words_splits_on_spaces_and_punctuation(separator):
    assert words(f"суп{separator}борщ") == ["суп", "борщ"]


@pytest.mark.parametrize("sign", list(".:()[]{}«»\"'—–-") + ["\u2019", "\u02bc"])
def test_query_words_strips_the_sign_from_both_edges(sign):
    assert words(f"{sign}борщ{sign} суп") == ["борщ", "суп"]


@pytest.mark.parametrize("word", ["по-русски", "node.js", "a_b", "100%", "c:\\dir", "c#", "м'яч"])
def test_query_words_keeps_signs_inside_a_word_and_wildcards(word):
    assert words(f"{word} борщ") == [word, "борщ"]


def test_query_words_drops_a_part_made_of_edge_signs_only():
    assert words("борщ — суп ...") == ["борщ", "суп"]


@pytest.mark.parametrize("n", [1, 9, 10])
def test_query_words_up_to_ten_words_is_not_truncated(n):
    from app.shared.search import query_words

    given = [f"w{i}" for i in range(n)]

    assert query_words(" ".join(given)) == (given, False)


@pytest.mark.parametrize("n", [11, 25])
def test_query_words_above_ten_words_keeps_the_first_ten_and_says_so(n):
    from app.shared.search import query_words

    given = [f"w{i}" for i in range(n)]

    assert query_words(" ".join(given)) == (given[:10], True)


def test_query_words_service_words_do_not_count_towards_the_limit():
    from app.shared.search import query_words

    given = [f"w{i}" for i in range(10)]

    assert query_words("найди видео про " + " ".join(given)) == (given, False)


@pytest.mark.parametrize(
    "word,expected",
    [("супы", "суп"), ("котами", "кот"), ("волосами", "волос"), ("волосы", "волос"), ("стрижку", "стрижк"),
     ("пасту", "паст"), ("борщ", "борщ"), ("python", "python")],
)
def test_stem_agreed_examples(word, expected):
    assert stem(word) == expected


@pytest.mark.parametrize("word,expected", [("м'ясами", "м'яс"), ("кофе-машинами", "кофе-машин")])
def test_stem_word_with_apostrophe_or_hyphen_loses_its_ending(word, expected):
    assert stem(word) == expected


@pytest.mark.parametrize("word", ["я", "мы", "оса", "сыр", "яму"])
def test_stem_word_shorter_than_four_letters_is_unchanged(word):
    assert stem(word) == word


@pytest.mark.parametrize(
    "word", ["рами", "мама", "дома", "юбки", "коту", "морями", "яблоками", "своїми", "котів", "їжаками"]
)
def test_stem_keeps_a_prefix_of_at_least_three_letters(word):
    cut = stem(word)

    assert word.startswith(cut) and len(cut) >= 3


@pytest.mark.parametrize(
    "word", ["videos", "pythonами", "котами2", "2024ами", "a_котами", "котами%", "#котами"]
)
def test_stem_word_with_other_characters_than_russian_or_ukrainian_letters_is_unchanged(word):
    assert stem(word) == word


@pytest.mark.parametrize("q,text,shown", [
    ("кот", "скот пасётся " + "а " * 60 + "вот кот спит", "кот спит"),
    ("п'ять", "слово " * 30 + "їх пʼять " + "слово " * 30, "пʼять"),
    ("пять", "слово " * 30 + "їх п'ять " + "слово " * 30, "п'ять"),
    ("#два_слова", "смотри два слова тут", "два слова"),
    ("bar", "foo_bar", "foo_bar"),
    ("15", "новый iphone-15", "iphone-15"),
])
def test_where_found_shows_the_word_the_search_vector_matched(q, text, shown):
    from app.api.search import parse, where_found
    from app.db.models import Video

    found = where_found(Video(transcript=text), [], parse(q)[0])

    assert found["field"] == "transcript" and shown in found["text"]


@pytest.mark.parametrize("q,text", [("кот", "скот"), ("#два_слова", "два словами"), ("ять", "п'ять")])
def test_where_found_ignores_a_match_inside_a_word(q, text):
    from app.api.search import parse, where_found
    from app.db.models import Video

    assert where_found(Video(transcript=text), [], parse(q)[0]) is None
