import re
import unicodedata

MAX_TAG_LEN = 32
MAX_TAGS_PER_VIDEO = 10


def normalize_tags(raw: list[str]) -> list[str]:
    """Control chars dropped, whitespace collapsed, casefolded, empty and duplicate names removed (order kept)."""
    out: dict[str, None] = {}
    for t in raw:
        t = re.sub(r"\s+", " ", t)
        t = "".join(c for c in t if not unicodedata.category(c).startswith("C")).strip().casefold()
        if t:
            out[t] = None
    return list(out)
