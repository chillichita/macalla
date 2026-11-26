"""Batch of several links in one message (step 1.5-H): one progress message, one summary, no separate cards."""
import asyncio
import logging
import time

from app.bot import ui
from app.bot.api_client import BotApiError
from app.bot.links import is_unsupported
from app.bot.messages import _ERR_CODES, Raw, esc, plural, t

log = logging.getLogger("macalla.bot")
LANG = ui.LANG
POLL = 3.0  # seconds between status polls
MAX_WAIT = 1800  # after this the batch stops waiting; the sweep sends cards for what is still running
_tasks: set[asyncio.Task] = set()
_BAD_LINK = {"invalid_url", "host_not_allowed", "unresolved_link"}


def _progress(k: int, n: int) -> str:
    return t(LANG, "batch_progress", k=k, n=n, word=plural(n, t(LANG, "plural_link")), bar=ui.progress_bar(k, n))


def _reason(v: dict) -> Raw:
    code = v.get("error_reason") if v.get("error_reason") in _ERR_CODES else "unknown"
    return Raw(t(LANG, f"card_err_{code}"))


async def _accept(api, store, tg: int, links: list[str]) -> dict:
    """Posts the links one by one. Returns the tracked ids and the counters for the summary."""
    r = {"track": [], "dups": [], "unsupported": 0, "bad": 0, "failed": 0, "rate": None, "rest": []}
    for n, url in enumerate(links):
        if is_unsupported(url):
            r["unsupported"] += 1
            continue
        try:
            res = await api.post_link(tg, url)
        except BotApiError as e:
            if e.status == 429 or e.code == "rate_limited":
                r["rate"], r["rest"] = e.retry_after or 60, links[n:]
                break
            r["bad" if e.code in _BAD_LINK else "failed"] += 1
            continue
        except Exception as e:  # one bad link must not drop the rest
            log.error("batch post_link crashed: %s", type(e).__name__)
            r["failed"] += 1
            continue
        if res.get("duplicate") and not res.get("requeued") and res.get("status") in ("done", "error"):
            r["dups"].append(res["id"])
            continue
        await store.set_batch(res["id"])
        r["track"].append(res["id"])
    return r


def _summary(r: dict, finals: dict[int, dict], pending: set[int], n_links: int) -> str:
    ok = [v for v in finals.values() if v.get("status") == "done"]
    bad = [v for v in finals.values() if v.get("status") == "error"]
    lines = [t(LANG, "batch_done", ok=len(ok), n=len(r["track"]))]
    if bad or r["failed"]:
        lines.append(t(LANG, "batch_errors", n=len(bad) + r["failed"]))
    lines.append("")
    for v in sorted(finals.values(), key=lambda x: x["id"]):
        if v.get("status") == "done":
            lines.append(t(LANG, "batch_line_ok", id=v["id"], title=(v.get("title") or "без названия")[:80]))
        else:
            lines.append(t(LANG, "batch_line_err", id=v["id"], reason=_reason(v)))
    if r["dups"]:
        lines.append("\n" + t(LANG, "batch_dups", ids=", ".join(f"#{i}" for i in r["dups"])))
    if r["unsupported"]:
        lines.append(t(LANG, "batch_unsupported", n=r["unsupported"]))
    if r["bad"]:
        lines.append(t(LANG, "batch_not_tiktok", n=r["bad"]))
    if pending:
        lines.append(t(LANG, "batch_unfinished", ids=", ".join(f"#{i}" for i in sorted(pending))))
    if r["rate"] is not None:
        lines.append("\n" + t(LANG, "batch_rate_limited", ok=n_links - len(r["rest"]), n=n_links, seconds=r["rate"]))
        lines.extend(esc(u[:200]) for u in r["rest"])  # 10 full-length links would not fit into one message
    return "\n".join(lines)


async def run(bot, api, store, tg: int, chat_id: int, links: list[str], *, sleep=asyncio.sleep, clock=time.monotonic) -> None:
    n_links = len(links)
    msg = await bot.send_message(chat_id=chat_id, text=_progress(0, n_links), parse_mode="HTML")
    r = await _accept(api, store, tg, links)
    n, finals, pending = len(r["track"]), {}, set(r["track"])
    deadline = clock() + MAX_WAIT
    try:
        while pending and clock() < deadline:
            for vid in list(pending):
                try:
                    v = await api.get_video(tg, vid)
                except BotApiError as e:
                    if e.code == "not_found":  # deleted meanwhile
                        pending.discard(vid)
                    continue
                if v.get("status") in ("done", "error"):
                    finals[vid] = v
                    pending.discard(vid)
            if pending:
                await ui.edit(bot, chat_id, msg.message_id, _progress(len(finals), n))
                await sleep(POLL)
        summary = _summary(r, finals, pending, n_links)
        if not await ui.edit(bot, chat_id, msg.message_id, summary):
            # raises on failure: nothing gets marked, so the sweep sends the cards
            await bot.send_message(chat_id=chat_id, text=summary, parse_mode="HTML")
        for vid in finals:  # the summary is the notification: no separate card
            try:
                await api.mark_notified(tg, vid)
            except Exception as e:
                log.warning("batch mark_notified failed: %s", type(e).__name__)
    finally:
        for vid in r["track"]:
            await store.end_batch(vid)  # unfinished videos get their cards from the sweep


def start(bot, api, store, tg: int, chat_id: int, links: list[str]) -> asyncio.Task:
    task = asyncio.create_task(_guarded(bot, api, store, tg, chat_id, links))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def _guarded(*args) -> None:
    try:
        await run(*args)
    except Exception as e:
        log.error("batch crashed: %s", type(e).__name__)
