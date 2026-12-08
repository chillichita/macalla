"""Links the rate limit refused: kept by the API and posted later, so that nobody has to send them again."""

import asyncio
import logging
import time

from app.bot import language
from app.bot.api_client import BotApiError
from app.bot.batch import BAD_LINK
from app.bot.messages import lang, t, use_lang
from app.config import settings
from app.shared.schemas import FINAL_STATUSES

log = logging.getLogger("macalla.bot")
INTERVAL = 5.0
# An empty queue is asked for less often, because each look is a request to the API.
IDLE = 30.0
# Errors of the link itself, which another try would only repeat.
REFUSED = {"photo_unsupported": "err_photo", "invalid_request": "err_bad_link",
           **{code: "err_bad_link" for code in BAD_LINK}}
# Errors that may belong to this one link: it waits behind the others, and is given up after MAX_TRIES.
SUSPECT = {"resolve_failed": "err_resolve", "internal_error": "err_internal", "unknown": "err_internal"}
# One try a minute at most, so an outage of the video site has half an hour or more to pass.
MAX_TRIES = 30
# (user, link) -> failed tries; a restart only gives the link a few more.
_tries: dict[tuple[int, str], int] = {}


async def _tell(bot, api, tg: int, key: str, url: str, **kw) -> bool:
    try:
        use_lang(await language.saved(api, tg))
        await bot.send_message(chat_id=tg, text=f"{t(lang(), key, **kw)}\n{url[:200]}", parse_mode=None)
        return True
    except Exception as e:
        log.warning("deferred reply failed: %s", type(e).__name__)
        return False


async def post_next(bot, api, store, tg: int) -> float | None:
    """Post the oldest waiting link of a user; return the seconds to leave the user alone, None to go on at once."""
    item = await api.first_link(tg)
    if item is None:
        return IDLE
    url = item["url"]
    try:
        res = await api.post_link(tg, url)
    except BotApiError as e:
        if e.status == 429 or e.code == "rate_limited":
            return float(e.retry_after or 60)
        key = REFUSED.get(e.code)
        if key is None and e.code in SUSPECT:
            _tries[tg, url] = _tries.get((tg, url), 0) + 1
            if _tries[tg, url] >= MAX_TRIES:
                key = SUSPECT[e.code]
            else:
                # Added before it is dropped, so that a failure in between cannot lose it.
                await api.defer_links(tg, [url])
                await api.drop_link(tg, item["id"])
                return 60.0
        if key is None:
            log.warning("deferred link postponed: status=%s code=%s", e.status, e.code)
            return 60.0
        # The link leaves the queue only once its owner has been told.
        if not await _tell(bot, api, tg, key, url):
            return 60.0
        _tries.pop((tg, url), None)
        await api.drop_link(tg, item["id"])
        return None
    # A new video gets its card when it is ready; a finished one would never be mentioned.
    if res.get("duplicate") and not res.get("requeued") and res.get("status") in FINAL_STATUSES:
        if not await _tell(bot, api, tg, "link_done" if res["status"] == "done" else "link_error", url, id=res["id"]):
            return 60.0
    # The card of a new attempt must come as a new message, not into the one of the earlier attempt.
    if res.get("requeued"):
        await store.forget_msg(tg, res["id"])
    # Dropped only after the API has it, so that a restart in between posts it again and the API sees a duplicate.
    await api.drop_link(tg, item["id"])
    _tries.pop((tg, url), None)
    return None


async def drain(bot, api, store, *, sleep=asyncio.sleep, clock=time.monotonic) -> None:
    until: dict[int, float] = {}
    while True:
        for tg in list(settings.allowed_user_ids):
            if clock() < until.get(tg, 0):
                continue
            try:
                while (wait := await post_next(bot, api, store, tg)) is None:
                    pass
            except Exception as e:
                log.error("deferred links crashed: %s", type(e).__name__)
                wait = 60.0
            until[tg] = clock() + wait
        await sleep(INTERVAL)
