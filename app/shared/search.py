"""Word rules of the search: how a query becomes words and how a word loses its ending."""

import re

MAX_WORDS = 10
# The API refuses a longer search query.
SEARCH_MAX = 200
# Both sides of a comparison are translated with this pair; SEARCH_EXPR in the models repeats it in SQL.
SIGNS, PLAIN_SIGNS = "ёЁ’ʼ", "еЕ''"
_TABLE = str.maketrans(SIGNS, PLAIN_SIGNS)
SERVICE_WORDS = frozenset((
    "найди", "найти", "знайди", "знайти", "покажи", "видео", "відео", "ролик", "мне", "мені", "про", "о", "об", "за",
    "то", "как", "як", "где", "де", "что", "що",
    # One-letter and two-letter prepositions match almost any text.
    "в", "у", "на", "с", "з", "по",
    "find", "show", "me", "video", "about", "the", "a", "of",
))
_SEPARATORS = re.compile(r"[\s,;!?…]+")
_EDGES = ".:()[]{}«»\"'—–-"
_CYRILLIC_WORD = re.compile(r"[а-яіїєґ'-]+")
MIN_STEM = 3
# Russian and Ukrainian endings, longest first so that the longest one that fits is cut.
_ENDINGS = tuple(sorted((
    "ами ями ого его ому ему ыми ими иях ией ием іях ією ові еві єві "
    "ах ях ов ев ей ой ый ий ая яя ое ее ые ие ую юю ых их ом ем ым им ам ям ою ею єю ию ия ии ів їв ій ої ії єї ію ія "
    "а я о е ы и у ю ь й і ї є"
).split(), key=len, reverse=True))


def normalize(text: str) -> str:
    return text.lower().translate(_TABLE)


def query_words(q: str) -> tuple[list[str], bool]:
    """Return the words to search for, without service words, and whether words over the limit were dropped."""
    words = [w for part in _SEPARATORS.split(normalize(q)) if (w := part.strip(_EDGES))]
    kept = [w for w in words if w not in SERVICE_WORDS] or words
    return kept[:MAX_WORDS], len(kept) > MAX_WORDS


def stem(word: str) -> str:
    """Cut the ending of a normalized Russian or Ukrainian word; other words come back unchanged."""
    if len(word) <= MIN_STEM or not _CYRILLIC_WORD.fullmatch(word):
        return word
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= MIN_STEM:
            return word[: -len(ending)]
    return word


def search_query(text: str) -> str:
    """Return the text as a search query; one that is too long loses its filler words first and is then cut."""
    if len(text) <= SEARCH_MAX:
        return text
    return (" ".join(query_words(text)[0]) or text)[:SEARCH_MAX]
