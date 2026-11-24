"""TikTok link validation. The dedup key is the video id, so short links, m./www. hosts and tracking params all collapse."""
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
TOTAL_TIMEOUT = 20  # whole resolve, so a slow server cannot hold a worker thread for 5 hops x 2 methods x 10 s
_VIDEO_PATH = re.compile(r"^/@([\w.\-]{0,64})/video/([1-9][0-9]{0,24})/?$", re.ASCII)  # ASCII digits, no leading zeros: one video, one hash
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f]")  # urlsplit drops \n and \t silently, http.client rejects them


def check_host(url: str) -> str:
    """http(s) only, no userinfo, default port, host on the allow-list. Returns the lowercased host."""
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
    if host in SHORT_HOSTS and p.scheme != "https":  # a plain-http hop could be rewritten on the way
        raise ApiError(422, "invalid_url")
    return host


def parse_video(url: str) -> tuple[str, str]:
    m = _VIDEO_PATH.match(urlsplit(url).path)
    if not m:
        raise ApiError(422, "invalid_url")
    return m.group(1), m.group(2)


def canonical_url(user: str, video_id: str) -> str:
    return f"https://www.tiktok.com/@{user or '_'}/video/{video_id}"  # short links redirect to /@/video/<id>: no author


def url_hash(video_id: str) -> str:
    return hashlib.sha256(f"tiktok:{video_id}".encode()).hexdigest()  # "tiktok:" keeps ids of future sources apart


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None  # 3xx surfaces as HTTPError so every hop can be checked before it is requested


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
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:  # timeouts and resets are OSError
            log.warning("resolve failed: %s", type(e).__name__)
            raise ApiError(502, "resolve_failed")
        raise ApiError(422, "unresolved_link")
    raise ApiError(422, "unresolved_link")


def resolve_short_link(url: str) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)  # no proxy from the environment
    deadline = time.monotonic() + TOTAL_TIMEOUT
    cur = url
    for _ in range(MAX_HOPS):
        check_host(cur)
        nxt = urljoin(cur, _next_location(opener, cur, deadline))
        if check_host(nxt) not in SHORT_HOSTS:
            try:
                parse_video(nxt)
            except ApiError:
                raise ApiError(422, "unresolved_link")
            return nxt
        cur = nxt
    raise ApiError(422, "unresolved_link")


def validate_and_hash(raw: str, resolve: Callable[[str], str] = resolve_short_link) -> tuple[str, str]:
    """Returns (canonical url, url_hash). The resolver is only called for short hosts; its result is re-checked."""
    if len(raw) > MAX_URL_LEN:
        raise ApiError(422, "invalid_url")
    raw = raw.strip()
    if _BAD_CHARS.search(raw):
        raise ApiError(422, "invalid_url")
    try:
        short = check_host(raw) in SHORT_HOSTS
    except ApiError as e:  # host_not_allowed is reserved for redirect targets; a foreign link is just unsupported
        raise ApiError(422, "invalid_url") if e.code == "host_not_allowed" else e
    final = resolve(raw) if short else raw
    check_host(final)
    user, vid = parse_video(final)
    return canonical_url(user, vid), url_hash(vid)
