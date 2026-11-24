import re
from urllib.parse import urlsplit

MAX_LINKS = 10  # the API allows 10 POST /api/links per minute
UNSUPPORTED_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "instagr.am")

_URL = re.compile(r"https?://\S+")
_TRAIL = ".,;:!?)>]»\"'"


def extract_links(text: str, entities: list | None = None) -> list[str]:
    found = [m.group().rstrip(_TRAIL) for m in _URL.finditer(text or "")]
    found += [e.url for e in entities or [] if e.type == "text_link" and e.url]
    return list(dict.fromkeys(found))


def is_unsupported(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in UNSUPPORTED_HOSTS)
