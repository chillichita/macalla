import asyncio
import html
import logging
import re
import time
import weakref

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from redis.exceptions import RedisError

from app.bot import language, ui
from app.bot.api_client import BotApiError
from app.bot.messages import (
    card_text,
    lang,
    t,
    use_lang,
)
from app.config import settings
from app.shared.schemas import FINAL_STATUSES, STAGES

log = logging.getLogger("macalla.bot")
GROUP, CONSUMER = "bot", "bot-1"
# A stream entry that keeps failing is dropped after this many seconds; the sweep still covers the video.
MAX_AGE = 86400
SWEEP_INTERVAL = 300
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


# One lock per event loop, so that the stream consumer and the sweep cannot send the same card twice.
def _lock() -> asyncio.Lock:
    return _locks.setdefault(asyncio.get_running_loop(), asyncio.Lock())


async def ensure_group(r) -> None:
    try:
        await r.xgroup_create(settings.events_stream, GROUP, id="0", mkstream=True)
    except RedisError as e:
        if "BUSYGROUP" not in str(e):
            raise


async def _mark(api, telegram_id: int, video_id: int) -> None:
    try:
        await api.mark_notified(telegram_id, video_id)
    # The card is already out; at worst the sweep sends it again.
    except Exception as e:
        log.warning("mark_notified failed for video %s: %s", video_id, type(e).__name__)


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


# A card Telegram rejects as HTML gets one plain-text try, so that it is not lost.
async def _send(bot, telegram_id: int, text: str, markup) -> None:
    try:
        await bot.send_message(chat_id=telegram_id, text=text, parse_mode="HTML", reply_markup=markup)
    except TelegramBadRequest as e:
        log.warning("card send rejected (%s), retrying as plain text", type(e).__name__)
        # Pass None explicitly: the default parse_mode is HTML, and _plain() has unescaped the video's own text.
        await bot.send_message(chat_id=telegram_id, text=_plain(text)[:4096], parse_mode=None)


async def deliver(bot, api, telegram_id: int, video_id: int, store) -> str:
    """Return "sent" or "skipped" for the card; raise on transient errors and mark a permanent refusal as shown."""
    async with _lock():
        v = await api.get_video(telegram_id, video_id)
        if v.get("status") not in FINAL_STATUSES or v.get("notified_at"):
            return "skipped"
        if await store.in_batch(telegram_id, video_id):
            # The batch summary covers this video and marks it shown.
            return "skipped"
        use_lang(await language.saved(api, telegram_id))
        markup = ui.card_kb(v)
        msg = await store.get_msg(telegram_id, video_id)
        lead = t(lang(), "accepted_lead", id=video_id)
        # Only the edited message can be the one that showed results; a new message below never is.
        if msg and await ui.edit(bot, msg[0], msg[1], card_text(lang(), v, lead=lead),
                                 ui.card_kb(v, back=await store.msg_has_back(telegram_id, video_id))):
            await _mark(api, telegram_id, video_id)
            return "sent"
        try:
            await _send(bot, telegram_id, card_text(lang(), v), markup)
        # Even plain text is refused, so mark the video to stop the sweep from retrying it.
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            log.warning("card for video %s refused: %s", video_id, type(e).__name__)
            await _mark(api, telegram_id, video_id)
            return "skipped"
        await _mark(api, telegram_id, video_id)
        return "sent"


async def show_stage(bot, api, telegram_id: int, video_id: int, stage: str, store) -> None:
    """Show a stage in the accepted message; a stage is stale soon, so a failure is not retried."""
    try:
        # Under the card lock a stage cannot overwrite a card that is being sent.
        async with _lock():
            msg = await store.get_msg(telegram_id, video_id)
            if not msg or await store.in_batch(telegram_id, video_id):
                return
            if (await api.get_video(telegram_id, video_id)).get("status") in FINAL_STATUSES:
                return
            use_lang(await language.saved(api, telegram_id))
            await ui.edit(bot, msg[0], msg[1], t(lang(), f"stage_{stage}", id=video_id))
    except Exception as e:
        log.warning("stage of video %s not shown: %s", video_id, type(e).__name__)


def _parse(fields: dict) -> tuple[int, int, str | None] | None:
    """Return the video, the user and the stage, which is None for a finished video."""
    try:
        # Redis returns None for an entry trimmed from the stream.
        if not isinstance(fields, dict):
            return None
        if fields.get("schema_version") != "1" or fields.get("event") not in ("video_finished", "video_stage"):
            return None
        stage = fields["stage"] if fields["event"] == "video_stage" else None
        if stage is not None and stage not in STAGES:
            return None
        return int(fields["video_id"]), int(fields["telegram_id"]), stage
    except (KeyError, ValueError, TypeError):
        return None


async def handle_entry(bot, api, entry_id: str, fields: dict, now=time.time, sleep=asyncio.sleep, *, store) -> bool:
    """Return True to ack the entry; a transient failure keeps it pending until it reaches MAX_AGE."""
    ev = _parse(fields)
    if ev is None:
        log.warning("event %s ignored: unknown or malformed", entry_id)
        return True
    video_id, telegram_id, stage = ev
    if telegram_id not in settings.allowed_user_ids:
        return True
    if stage:
        await show_stage(bot, api, telegram_id, video_id, stage, store)
        return True
    try:
        await deliver(bot, api, telegram_id, video_id, store)
        return True
    except BotApiError as e:
        if not (e.status == 0 or e.status == 429 or e.status >= 500):
            log.log(logging.ERROR if e.status in (401, 403) else logging.INFO,
                    "event %s dropped: status=%s code=%s", entry_id, e.status, e.code)
            return True
        log.warning("event %s postponed: status=%s code=%s", entry_id, e.status, e.code)
    except TelegramRetryAfter as e:
        await sleep(e.retry_after)
    except Exception as e:
        log.warning("event %s postponed: %s", entry_id, type(e).__name__)
    return (now() - int(entry_id.split("-")[0]) / 1000) > MAX_AGE


async def _read(r, rid: str, block):
    resp = await r.xreadgroup(GROUP, CONSUMER, {settings.events_stream: rid}, count=10, block=block)
    return [e for _, entries in resp for e in entries]


async def consume(bot, api, r, sleep=asyncio.sleep, now=time.time, *, store) -> None:
    """Consume the stream until cancelled, handling own unacked entries before new ones."""
    stuck, need_group = 0, True
    while True:
        failed = False
        try:
            if need_group:
                await ensure_group(r)
                need_group = False
            history = await _read(r, "0", None)
            # Skip the blocking read while history remains, so that a stuck entry does not hold back new ones.
            for entries in (history, await _read(r, ">", None if history else 5000)):
                for entry_id, fields in entries:
                    try:
                        ack = await handle_entry(bot, api, entry_id, fields, now=now, sleep=sleep, store=store)
                    except Exception as e:
                        log.error("event %s crashed: %s", entry_id, type(e).__name__)
                        ack = False
                    if ack:
                        await r.xack(settings.events_stream, GROUP, entry_id)
                    else:
                        failed = True
        except (RedisError, OSError) as e:
            log.warning("redis error in consumer: %s", type(e).__name__)
            need_group = True
            await sleep(5)
            continue
        stuck = stuck + 1 if failed else 0
        if failed:
            await sleep(min(2 ** (stuck - 1), 60))


async def sweep(bot, api, store) -> int:
    """Send cards for finished videos not yet marked as notified and return the number sent."""
    sent = 0
    for telegram_id in list(settings.allowed_user_ids):
        try:
            items = (await api.list_unnotified(telegram_id))["items"]
        except Exception as e:
            log.warning("sweep: list failed: %s", type(e).__name__)
            continue
        for v in items:
            try:
                sent += await deliver(bot, api, telegram_id, v["id"], store) == "sent"
            except Exception as e:
                log.warning("sweep: video %s postponed: %s", v.get("id"), type(e).__name__)
    return sent


async def sweep_loop(bot, api, sleep=asyncio.sleep, *, store) -> None:
    while True:
        try:
            await sweep(bot, api, store)
        except Exception as e:
            log.error("sweep crashed: %s", type(e).__name__)
        await sleep(SWEEP_INTERVAL)
