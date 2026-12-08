import asyncio
import logging
import time

from app.bot import language, ui
from app.bot.api_client import BotApiError
from app.bot.links import is_unsupported
from app.bot.messages import (
    Raw,
    display_title,
    lang,
    plural,
    short_reason,
    t,
    use_lang,
)
from app.config import settings
from app.shared.schemas import FINAL_STATUSES

log = logging.getLogger("macalla.bot")
POLL_SECONDS = 3.0
# After this many seconds the batch stops waiting, and the sweep sends the remaining cards.
MAX_WAIT = 1800
_tasks: set[asyncio.Task] = set()
BAD_LINK = {"invalid_url", "host_not_allowed", "unresolved_link"}


def _progress(k: int, n: int) -> str:
    return t(lang(), "batch_progress", k=k, n=n, word=plural(n, t(lang(), "plural_link")), bar=ui.progress_bar(k, n))


async def _queue(api, tg: int, r: dict, urls: list[str]) -> None:
    if not urls:
        return
    try:
        await api.defer_links(tg, urls)
    except BotApiError as lost:
        log.warning("links not queued: status=%s code=%s", lost.status, lost.code)
        # Not queued means not accepted, and the summary must not promise them.
        r["failed"] += len(urls)
    else:
        r["rest"] += urls


async def _accept(api, store, tg: int, links: list[str]) -> dict:
    r = {"track": [], "dups": [], "unsupported": 0, "photo": 0, "bad": 0, "failed": 0, "rest": []}
    supported = [u for u in links if not is_unsupported(u)]
    r["unsupported"] = len(links) - len(supported)
    # What the minute limit cannot take is stored first, because this task is lost with a restart.
    now, later = supported[:settings.api_rate_limit], supported[settings.api_rate_limit:]
    await _queue(api, tg, r, later)
    for n, url in enumerate(now):
        try:
            res = await api.post_link(tg, url)
        except BotApiError as e:
            if e.status == 429 or e.code == "rate_limited":
                await _queue(api, tg, r, now[n:])
                break
            r["photo" if e.code == "photo_unsupported" else "bad" if e.code in BAD_LINK else "failed"] += 1
            continue
        except Exception as e:
            log.error("batch post_link crashed: %s", type(e).__name__)
            r["failed"] += 1
            continue
        if res.get("duplicate") and not res.get("requeued") and res.get("status") in FINAL_STATUSES:
            r["dups"].append(res["id"])
            continue
        # Once the batch stops waiting, a stage must not find the message of an earlier attempt.
        if res.get("requeued"):
            await store.forget_msg(tg, res["id"])
        await store.set_batch(tg, res["id"])
        r["track"].append(res["id"])
    return r


def _summary(r: dict, finals: dict[int, dict], pending: set[int], n_links: int) -> str:
    ok = [v for v in finals.values() if v.get("status") == "done"]
    bad = [v for v in finals.values() if v.get("status") == "error"]
    if r["track"]:
        head = t(lang(), "batch_done", ok=len(ok), n=len(r["track"]))
    else:
        refused = r["unsupported"] or r["photo"] or r["bad"] or r["failed"] or r["rest"]
        head = t(lang(), "batch_all_dups" if r["dups"] and not refused else "batch_nothing_new")
    # With everything waiting in the queue, "nothing new" would read as a refusal.
    lines = [] if r["rest"] and not (r["track"] or r["dups"]) else [head]
    if bad or r["failed"]:
        lines.append(t(lang(), "batch_errors", n=len(bad) + r["failed"]))
    if finals:
        lines.append("")
    for v in sorted(finals.values(), key=lambda x: x["id"]):
        if v.get("status") == "done":
            lines.append(t(lang(), "batch_line_ok", id=v["id"], title=(display_title(lang(), v) or t(lang(), "untitled"))[:80]))
        else:
            lines.append(t(lang(), "batch_line_err", id=v["id"], reason=Raw(short_reason(lang(), v))))
    if r["dups"]:
        lines.append("\n" + t(lang(), "batch_dups", ids=", ".join(f"#{i}" for i in r["dups"])))
    if r["unsupported"]:
        lines.append(t(lang(), "batch_unsupported", n=r["unsupported"]))
    if r["photo"]:
        lines.append(t(lang(), "batch_photo", n=r["photo"]))
    if r["bad"]:
        lines.append(t(lang(), "batch_not_tiktok", n=r["bad"]))
    if pending:
        lines.append(t(lang(), "batch_unfinished", ids=", ".join(f"#{i}" for i in sorted(pending))))
    if r["rest"]:
        lines.append("\n" + t(lang(), "batch_queued", ok=len(r["track"]) + len(r["dups"]), n=n_links, left=len(r["rest"])))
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
                    if e.code == "not_found":
                        pending.discard(vid)
                    continue
                if v.get("status") in FINAL_STATUSES:
                    finals[vid] = v
                    pending.discard(vid)
            if pending:
                await ui.edit(bot, chat_id, msg.message_id, _progress(len(finals), n))
                await sleep(POLL_SECONDS)
        # The batch may have run for long, so the totals follow the language saved by now.
        try:
            use_lang(await language.saved(api, tg))
        except Exception as e:
            log.warning("batch language unknown: %s", type(e).__name__)
        summary = _summary(r, finals, pending, n_links)
        numbers = ui.numbers_kb(sorted({*finals, *r["dups"], *pending}))
        if not await ui.edit(bot, chat_id, msg.message_id, summary, numbers):
            # A failed send raises before anything is marked, so the sweep sends the cards.
            await bot.send_message(chat_id=chat_id, text=summary, parse_mode="HTML", reply_markup=numbers)
        # The summary is the notification, so no separate card follows.
        for vid in finals:
            try:
                await api.mark_notified(tg, vid)
            except Exception as e:
                log.warning("batch mark_notified failed: %s", type(e).__name__)
    finally:
        for vid in r["track"]:
            await store.end_batch(tg, vid)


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
