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

TIKTOK_HOSTS = frozenset({"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"})
INSTAGRAM_HOSTS = frozenset({"instagram.com", "www.instagram.com", "m.instagram.com", "instagr.am", "www.instagr.am"})
ALLOWED_HOSTS = TIKTOK_HOSTS | INSTAGRAM_HOSTS
SHORT_HOSTS = frozenset({"vm.tiktok.com", "vt.tiktok.com"})
MAX_URL_LEN = 2048
MAX_HOPS = 5
HOP_TIMEOUT = 10
# This caps the whole resolve, so that a slow server cannot hold a thread for every hop and method timeout.
TOTAL_TIMEOUT = 20
# Accept ASCII digits without leading zeros, so that one video always gives one hash.
_POST_PATH = re.compile(r"^/@([\w.\-]{0,64})/(video|photo)/([1-9][0-9]{0,24})/?$", re.ASCII)
# The shortcode is case sensitive, and an optional author name may come before it.
_IG_PATH = re.compile(r"^/(?:(p|reel|reels|tv)|[\w.]{1,30}/(p|reel))/([A-Za-z0-9_-]{5,64})/?$", re.ASCII)
_IG_SHARE = re.compile(r"^/share/(?:(?:p|reel)/)?[A-Za-z0-9_-]{5,64}/?$", re.ASCII)
# urlsplit silently drops newlines and tabs, and http.client rejects them.
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f]")


def check_host(url: str) -> str:
    """Return the lowercased host, or raise ApiError 422 unless the URL passes the allow-list."""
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


def source_of(host: str) -> str:
    return "instagram" if host in INSTAGRAM_HOSTS else "tiktok"


def _is_redirect(url: str) -> bool:
    """Tell whether the URL names no post itself and has to be resolved."""
    host = check_host(url)
    if host in INSTAGRAM_HOSTS and _IG_SHARE.match(urlsplit(url).path):
        # A plain-http hop could be rewritten on the way, as for the short hosts.
        if urlsplit(url).scheme != "https":
            raise ApiError(422, "invalid_url")
        return True
    return host in SHORT_HOSTS


def parse_post(url: str) -> tuple[str, str, str]:
    """Return (stored url, url_hash, source) of a URL that names a video post."""
    source = source_of(check_host(url))
    if source == "tiktok":
        user, video_id = parse_video(url)
        return canonical_url(user, video_id), url_hash(video_id), source
    m = _IG_PATH.match(urlsplit(url).path)
    if not m:
        raise ApiError(422, "invalid_url")
    code = m.group(3)
    # A reel keeps its form; every other post, old IGTV ones too, is a /p/ one.
    kind = "reel" if (m.group(1) or m.group(2)) in ("reel", "reels") else "p"
    return f"https://www.instagram.com/{kind}/{code}/", url_hash(code, source), source


def canonical_url(user: str, video_id: str) -> str:
    # Short links redirect to /@/video/<id>, which has no author.
    return f"https://www.tiktok.com/@{user or '_'}/video/{video_id}"


def url_hash(video_id: str, source: str = "tiktok") -> str:
    # The prefix keeps the ids of the sources apart.
    return hashlib.sha256(f"{source}:{video_id}".encode()).hexdigest()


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
        if not _is_redirect(nxt):
            try:
                parse_post(nxt)
            except ApiError as e:
                raise e if e.code == "photo_unsupported" else ApiError(422, "unresolved_link")
            return nxt
        cur = nxt
    raise ApiError(422, "unresolved_link")


def validate_and_hash(raw: str, resolve: Callable[[str], str] = resolve_short_link) -> tuple[str, str, str]:
    """Return (stored url, url_hash, source), or raise ApiError for a rejected or unresolvable link."""
    if len(raw) > MAX_URL_LEN:
        raise ApiError(422, "invalid_url")
    raw = raw.strip()
    if _BAD_CHARS.search(raw):
        raise ApiError(422, "invalid_url")
    try:
        short = _is_redirect(raw)
    # host_not_allowed is reserved for redirect targets; a foreign link is just unsupported.
    except ApiError as e:
        raise ApiError(422, "invalid_url") if e.code == "host_not_allowed" else e
    if not short:
        return parse_post(raw)
    final = resolve(raw)
    try:
        return parse_post(final)
    except ApiError as e:
        raise ApiError(422, "unresolved_link") if e.code == "invalid_url" else e
