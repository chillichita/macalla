import hashlib
import http.client
import logging
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

from app.api.errors import ApiError

log = logging.getLogger("macalla.api")

ALLOWED_HOSTS = frozenset({"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"})
SHORT_HOSTS = frozenset({"vm.tiktok.com", "vt.tiktok.com"})
MAX_URL_LEN = 2048
MAX_HOPS = 5
HOP_TIMEOUT = 10
# This caps the whole resolve, so that a slow server cannot hold a thread for every hop and method timeout.
TOTAL_TIMEOUT = 20
# Accept ASCII digits without leading zeros, so that one video always gives one hash.
_POST_PATH = re.compile(r"^/@([\w.\-]{0,64})/(video|photo)/([1-9][0-9]{0,24})/?$", re.ASCII)
# urlsplit silently drops newlines and tabs, and http.client rejects them.
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f]")


def check_host(url: str) -> str:
    """Return the lowercased host, or raise ApiError 422 unless the URL passes the TikTok allow-list."""
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        raise ApiError(422, "invalid_url")
    if p.scheme not in ("http", "https") or "@" in p.netloc or port not in (None, 80, 443):
        raise ApiError(422, "invalid_url")
    host = (p.hostname or "").lower()
    if not host or not host.isascii():
        raise ApiError(422, "invalid_url")
    if host not in ALLOWED_HOSTS:
        raise ApiError(422, "host_not_allowed")
    # A plain-http hop to a short host could be rewritten on the way.
    if host in SHORT_HOSTS and p.scheme != "https":
        raise ApiError(422, "invalid_url")
    return host


def parse_video(url: str) -> tuple[str, str]:
    m = _POST_PATH.match(urlsplit(url).path)
    if not m:
        raise ApiError(422, "invalid_url")
    user, kind, video_id = m.groups()
    if kind == "photo":
        raise ApiError(422, "photo_unsupported")
    return user, video_id


def canonical_url(user: str, video_id: str) -> str:
    # Short links redirect to /@/video/<id>, which has no author.
    return f"https://www.tiktok.com/@{user or '_'}/video/{video_id}"


def url_hash(video_id: str) -> str:
    # The "tiktok:" prefix keeps the ids of future sources apart.
    return hashlib.sha256(f"tiktok:{video_id}".encode()).hexdigest()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        # Returning None surfaces a 3xx as HTTPError, so each hop is checked before it is requested.
        return None


def _next_location(opener, url: str, deadline: float) -> str:
    for method in ("HEAD", "GET"):
        left = deadline - time.monotonic()
        if left <= 0:
            raise ApiError(502, "resolve_failed")
        req = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with opener.open(req, timeout=min(HOP_TIMEOUT, left)):
                pass
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400 and e.headers.get("Location"):
                return e.headers["Location"]
            if e.code == 405 and method == "HEAD":
                continue
        # Timeouts and resets arrive as OSError, not only as URLError.
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            log.warning("resolve failed: %s", type(e).__name__)
            raise ApiError(502, "resolve_failed")
        raise ApiError(422, "unresolved_link")
    raise ApiError(422, "unresolved_link")


def resolve_short_link(url: str) -> str:
    # The empty ProxyHandler stops a proxy from the environment being used.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    deadline = time.monotonic() + TOTAL_TIMEOUT
    cur = url
    for _ in range(MAX_HOPS):
        check_host(cur)
        nxt = urljoin(cur, _next_location(opener, cur, deadline))
        if check_host(nxt) not in SHORT_HOSTS:
            try:
                parse_video(nxt)
            except ApiError as e:
                raise e if e.code == "photo_unsupported" else ApiError(422, "unresolved_link")
            return nxt
        cur = nxt
    raise ApiError(422, "unresolved_link")


def validate_and_hash(raw: str, resolve: Callable[[str], str] = resolve_short_link) -> tuple[str, str]:
    """Return (canonical url, url_hash), or raise ApiError for a rejected or unresolvable link."""
    if len(raw) > MAX_URL_LEN:
        raise ApiError(422, "invalid_url")
    raw = raw.strip()
    if _BAD_CHARS.search(raw):
        raise ApiError(422, "invalid_url")
    try:
        short = check_host(raw) in SHORT_HOSTS
    # host_not_allowed is reserved for redirect targets; a foreign link is just unsupported.
    except ApiError as e:
        raise ApiError(422, "invalid_url") if e.code == "host_not_allowed" else e
    final = resolve(raw) if short else raw
    check_host(final)
    user, vid = parse_video(final)
    return canonical_url(user, vid), url_hash(vid)
