"""Telegram handlers (step 1.5-A): whitelist, link intake. Texts live in app.bot.messages."""
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS, extract_links, is_unsupported
from app.bot.messages import t
from app.config import settings

log = logging.getLogger("macalla.bot")
router = Router()
LANG = "ru"  # shortcut: users.language is not read (no API field); interface language from Telegram is planned after 1.6

_BAD_LINK = {"invalid_url", "host_not_allowed", "unresolved_link"}
_UNAVAILABLE = {"queue_unavailable", "rate_limiter_unavailable", "api_unavailable"}


def is_allowed(message: Message) -> bool:
    return (
        message.chat.type == "private"
        and message.from_user is not None
        and message.from_user.id in settings.allowed_user_ids
    )


def _result_text(res: dict) -> str:
    i = res["id"]
    if not res.get("duplicate"):
        return t(LANG, "link_new", id=i)
    if res.get("requeued"):
        return t(LANG, "link_requeued", id=i)
    return t(LANG, {"done": "link_done", "error": "link_error"}.get(res.get("status"), "link_in_progress"), id=i)


def _error_key(e: BotApiError) -> str:
    if e.code in _BAD_LINK:
        return "err_bad_link"
    if e.code == "resolve_failed":
        return "err_resolve"
    if e.code in _UNAVAILABLE or (e.status >= 500 and e.code == "unknown"):
        return "err_unavailable"
    return "err_internal"


@router.message(Command("start", "help"))
async def on_help(message: Message) -> None:
    if is_allowed(message):
        await message.answer(t(LANG, "help"))


@router.message(F.text)
async def on_text(message: Message, api: ApiClient) -> None:
    if not message.text or not is_allowed(message):
        return
    links = extract_links(message.text, message.entities)
    if not links:
        await message.answer(t(LANG, "help"))
        return
    todo, dropped = links[:MAX_LINKS], len(links) - MAX_LINKS
    lines: list[str] = []
    for n, url in enumerate(todo, 1):
        if is_unsupported(url):
            text = t(LANG, "link_unsupported")
        else:
            try:
                text = _result_text(await api.post_link(message.from_user.id, url))
            except BotApiError as e:
                log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING,
                        "post_link failed: status=%s code=%s", e.status, e.code)  # 4xx auth = misconfigured key/whitelist
                if e.status == 429 or e.code == "rate_limited":
                    lines.append(t(LANG, "rate_limited", seconds=e.retry_after or 60, left=len(todo) - n + 1))
                    break
                text = t(LANG, _error_key(e))
            except Exception as e:  # one bad link must not drop the rest
                log.error("post_link crashed: %s", type(e).__name__)
                text = t(LANG, "err_internal")
        lines.append(f"{n}. {text}" if len(todo) > 1 else text)  # text is already escaped by t()
    if dropped > 0:
        lines.append(t(LANG, "dropped", max=MAX_LINKS, dropped=dropped))
    await message.answer("\n".join(lines))
