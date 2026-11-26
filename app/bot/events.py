"""Result cards (step 1.5-B): Redis Stream consumer plus a periodic sweep over videos.notified_at."""
import asyncio
import html
import logging
import re
import time
import weakref

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from redis.exceptions import RedisError

from app.bot.api_client import BotApiError
from app.bot import ui
from app.bot.messages import card_text, t
from app.config import settings

log = logging.getLogger("macalla.bot")
GROUP, CONSUMER = "bot", "bot-1"
MAX_AGE = 86400  # a stream entry that keeps failing is dropped after a day; the sweep still covers the video
SWEEP_INTERVAL = 300
LANG = "ru"  # shortcut: same as handlers.LANG
_FINAL = ("done", "error")
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _lock() -> asyncio.Lock:
    """One lock per event loop: the stream consumer and the sweep must not send the same card twice."""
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
    except Exception as e:  # the card is out; worst case the sweep sends it again
        log.warning("mark_notified failed for video %s: %s", video_id, type(e).__name__)


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


async def _send(bot, telegram_id: int, text: str, markup) -> None:
    """HTML first; if Telegram rejects it (bad markup, too long) one plain-text try, so the card is not lost."""
    try:
        await bot.send_message(chat_id=telegram_id, text=text, parse_mode="HTML", reply_markup=markup)
    except TelegramBadRequest as e:
        log.warning("card send rejected (%s), retrying as plain text", type(e).__name__)
        # explicit None: the bot's default parse_mode is HTML, and _plain() has unescaped the video's own text
        await bot.send_message(chat_id=telegram_id, text=_plain(text)[:4096], parse_mode=None)


async def deliver(bot, api, telegram_id: int, video_id: int, store=None) -> str:
    """Shows the card (edits the 'accepted' message when known, else sends a new one) unless the video is not finished,
    already shown, or part of a running batch. Transient errors propagate; a refusal that a retry cannot fix is marked as shown."""
    async with _lock():
        v = await api.get_video(telegram_id, video_id)
        if v.get("status") not in _FINAL or v.get("notified_at"):
            return "skipped"
        if store is not None and await store.in_batch(video_id):
            return "skipped"  # the batch summary covers it and marks it shown
        markup = ui.card_kb(v)
        msg = await store.get_msg(video_id) if store is not None else None
        if msg and await ui.edit(bot, msg[0], msg[1], card_text(LANG, v, lead=t(LANG, "accepted_lead", id=video_id)), markup):
            await _mark(api, telegram_id, video_id)
            return "sent"
        try:
            await _send(bot, telegram_id, card_text(LANG, v), markup)
        except (TelegramForbiddenError, TelegramBadRequest) as e:  # even plain text is refused: stop the sweep from retrying it
            log.warning("card for video %s refused: %s", video_id, type(e).__name__)
            await _mark(api, telegram_id, video_id)
            return "skipped"
        await _mark(api, telegram_id, video_id)
        return "sent"


def _parse(fields: dict) -> tuple[int, int] | None:
    try:
        if not isinstance(fields, dict):  # redis returns None for an entry trimmed from the stream
            return None
        if fields.get("schema_version") != "1" or fields.get("event") != "video_finished":
            return None
        return int(fields["video_id"]), int(fields["telegram_id"])
    except (KeyError, ValueError, TypeError):
        return None


async def handle_entry(bot, api, entry_id: str, fields: dict, now=time.time, sleep=asyncio.sleep, store=None) -> bool:
    """True = ack. Permanent reasons are acked without a card; temporary ones stay pending for a day."""
    ev = _parse(fields)
    if ev is None:
        log.warning("event %s ignored: unknown or malformed", entry_id)
        return True
    video_id, telegram_id = ev
    if telegram_id not in settings.allowed_user_ids:
        return True
    try:
        await deliver(bot, api, telegram_id, video_id, store)
        return True
    except BotApiError as e:
        if not (e.status == 0 or e.status == 429 or e.status >= 500):
            log.log(logging.ERROR if e.status in (401, 403) else logging.INFO,
                    "event %s dropped: status=%s code=%s", entry_id, e.status, e.code)  # 404: video deleted
            return True
        log.warning("event %s postponed: status=%s code=%s", entry_id, e.status, e.code)
    except TelegramRetryAfter as e:
        await sleep(e.retry_after)
    except Exception as e:  # network errors and anything unexpected: try again until the entry is a day old
        log.warning("event %s postponed: %s", entry_id, type(e).__name__)
    return (now() - int(entry_id.split("-")[0]) / 1000) > MAX_AGE


async def _read(r, rid: str, block):
    resp = await r.xreadgroup(GROUP, CONSUMER, {settings.events_stream: rid}, count=10, block=block)
    return [e for _, entries in resp for e in entries]


async def consume(bot, api, r, sleep=asyncio.sleep, now=time.time, store=None) -> None:
    """Endless: own unacked history first, then new entries; ends only when cancelled."""
    stuck, need_group = 0, True
    while True:
        failed = False
        try:
            if need_group:
                await ensure_group(r)
                need_group = False
            history = await _read(r, "0", None)
            # new entries are read without blocking while history is non-empty, so a stuck entry delays nothing
            for entries in (history, await _read(r, ">", None if history else 5000)):
                for entry_id, fields in entries:
                    try:
                        ack = await handle_entry(bot, api, entry_id, fields, now=now, sleep=sleep, store=store)
                    except Exception as e:  # a bug must not kill the loop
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


async def sweep(bot, api, store=None) -> int:
    """Sends cards for finished videos with notified_at IS NULL (lost events, bot downtime). Returns the number sent."""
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


async def sweep_loop(bot, api, sleep=asyncio.sleep, store=None) -> None:
    while True:
        try:
            await sweep(bot, api, store)
        except Exception as e:
            log.error("sweep crashed: %s", type(e).__name__)
        await sleep(SWEEP_INTERVAL)
