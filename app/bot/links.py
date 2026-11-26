import re
from urllib.parse import urlsplit

MAX_LINKS = 10  # the API allows 10 POST /api/links per minute
UNSUPPORTED_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "instagr.am")

_URL = re.compile(r"https?://\S+")
# a link pasted without the scheme: only known hosts and only with a path, so plain words like "tiktok.com" stay text
_BARE = re.compile(r"(?<![\w@./:-])((?:[a-z0-9-]+\.)*(?:tiktok\.com|youtube\.com|youtu\.be|instagram\.com|instagr\.am)/\S+)", re.I)
_TRAIL = ".,;:!?)>]»\"'"


def _is_lite_promo(url: str) -> bool:
    """The 'shared via TikTok Lite' text carries a second link to the app page: not a video."""
    try:
        return urlsplit(url).path.lower().startswith("/tiktoklite")
    except ValueError:
        return False


def extract_links(text: str, entities: list | None = None) -> list[str]:
    found = [m.group().rstrip(_TRAIL) for m in _URL.finditer(text or "")]
    found += ["https://" + m.group(1).rstrip(_TRAIL) for m in _BARE.finditer(text or "")]
    found += [e.url for e in entities or [] if e.type == "text_link" and e.url]
    return [u for u in dict.fromkeys(found) if not _is_lite_promo(u)]


def is_unsupported(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in UNSUPPORTED_HOSTS)
