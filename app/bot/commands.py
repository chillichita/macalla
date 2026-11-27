import logging
import re

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import callbacks
from app.bot.api_client import ApiClient, BotApiError
from app.bot.handlers import UNAVAILABLE, is_allowed
from app.bot.messages import DEFAULT_LANG, Raw, cut, esc, t, tg_len
from app.shared.schemas import NOTE_MAX

log = logging.getLogger("macalla.bot")
router = Router()

LIST_LIMIT, LIST_MAX = 10, 4096
_TAG = re.compile(r'([+-])(?:"([^"]*)"|“([^”]*)”|«([^»]*)»|([^\s"“«]\S*))(?=\s|$)')
_ERR_KEY = {"retry_limit": "cmd_retry_limit", "not_retryable": "cmd_not_retryable", "invalid_tags": "cmd_invalid_tags",
            "empty_patch": "cmd_invalid_tags", "invalid_request": "cmd_bad_query"}


def parse_id(arg: str | None) -> int | None:
    # Match ASCII digits only, because \d would accept other scripts.
    m = re.fullmatch(r"[0-9]{1,9}", (arg or "").strip())
    return int(m.group()) or None if m else None


def parse_tag_args(arg: str | None) -> tuple[list[str], list[str]] | None:
    """Return (added, removed) names from '+a -"two words"', or None if any token is malformed."""
    s, pos, add, rem = (arg or "").strip(), 0, [], []
    if not s:
        return None
    while pos < len(s):
        m = _TAG.match(s, pos)
        name = next((g for g in m.groups()[1:] if g is not None), "").strip() if m else ""
        if not name:
            return None
        (add if m.group(1) == "+" else rem).append(name)
        pos = m.end()
        while pos < len(s) and s[pos].isspace():
            pos += 1
    return add, rem


def list_text(lang: str | None, data: dict) -> str:
    items = data.get("items") or []
    if not items:
        return t(lang, "cmd_empty_search")
    for div in (1, 2, 4, 8, 16):
        lines = []
        for v in items:
            line = f"#{v['id']} {'✅' if v.get('status') == 'done' else '❌' if v.get('status') == 'error' else '⏳'}"
            if v.get("title"):
                line += " " + esc(cut(v["title"], max(80 // div, 2), collapse=True))
            tags = (v.get("ai_tags") or []) + (v.get("user_tags") or [])
            if tags:
                line += " · " + ", ".join(esc(cut(x, max(32 // div, 2), collapse=True)) for x in tags[:3])
            lines.append(line)
        text = "\n".join(lines) + "\n" + t(lang, "cmd_shown", n=len(items), total=data.get("total", len(items)))
        if tg_len(text) <= LIST_MAX:
            break
    return text


async def _reply(message: Message, vid: int | None, call, ok) -> None:
    try:
        text = ok(await call)
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "command failed: status=%s code=%s", e.status, e.code)
        if e.code == "not_found":
            text = t(DEFAULT_LANG, "cmd_not_found", id=vid or 0)
        elif e.code in ("retry_limit", "not_retryable"):
            text = t(DEFAULT_LANG, _ERR_KEY[e.code], id=vid or 0)
        elif e.code in _ERR_KEY:
            text = t(DEFAULT_LANG, _ERR_KEY[e.code])
        elif e.status == 429 or e.code == "rate_limited":
            text = t(DEFAULT_LANG, "cmd_rate_limited", seconds=e.retry_after or 60)
        elif e.code in UNAVAILABLE or e.status >= 500:
            text = t(DEFAULT_LANG, "err_unavailable")
        else:
            text = t(DEFAULT_LANG, "err_internal")
    except Exception as e:
        log.error("command crashed: %s", type(e).__name__)
        text = t(DEFAULT_LANG, "err_internal")
    await message.answer(text)


def _split(command: CommandObject) -> tuple[int | None, str]:
    parts = (command.args or "").split(None, 1) + ["", ""]
    return parse_id(parts[0]), parts[1].strip()


def _tags_text(v: dict) -> str:
    tags = (v.get("ai_tags") or []) + (v.get("user_tags") or [])
    if not tags:
        return t(DEFAULT_LANG, "cmd_tags_none", id=v["id"])
    return t(DEFAULT_LANG, "cmd_tags_now", id=v["id"], tags=Raw(", ".join(esc(x) for x in tags)))


def _listing(empty_key: str):
    return lambda data: list_text(DEFAULT_LANG, data) if data.get("items") else t(DEFAULT_LANG, empty_key)


@router.message(Command("search"))
async def on_search(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext) -> None:
    if not is_allowed(message):
        return
    q = (command.args or "").strip()
    if not q:
        await callbacks.end_mode(state)
        await callbacks.open_find(message, state, bot)
        return
    await _guard(message, callbacks.open_results(message, api, state, bot, q[:200]))


@router.message(Command("archive"))
async def on_archive(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    if is_allowed(message):
        await _guard(message, callbacks.open_results(message, api, state, bot, None))


async def _guard(message: Message, coro) -> None:
    try:
        await coro
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "command failed: status=%s code=%s", e.status, e.code)
        key = "cmd_rate_limited" if e.status == 429 else "err_unavailable" if e.code in UNAVAILABLE or e.status >= 500 else "err_internal"
        await message.answer(t(DEFAULT_LANG, key, seconds=e.retry_after or 60))
    except Exception as e:
        log.error("command crashed: %s", type(e).__name__)
        await message.answer(t(DEFAULT_LANG, "err_internal"))


@router.message(Command("list"))
async def on_list(message: Message, api: ApiClient) -> None:
    if not is_allowed(message):
        return
    await _reply(message, None, api.list_videos(message.from_user.id, LIST_LIMIT), _listing("cmd_empty_list"))


@router.message(Command("tag"))
async def on_tag(message: Message, command: CommandObject, api: ApiClient) -> None:
    if not is_allowed(message):
        return
    vid, rest = _split(command)
    parsed = parse_tag_args(rest) if vid else None
    if parsed is None:
        await message.answer(t(DEFAULT_LANG, "cmd_usage_tag"))
        return
    await _reply(message, vid, api.patch_tags(message.from_user.id, vid, *parsed), _tags_text)


@router.message(Command("note"))
async def on_note(message: Message, command: CommandObject, api: ApiClient) -> None:
    if not is_allowed(message):
        return
    vid, rest = _split(command)
    if not vid or not rest:
        await message.answer(t(DEFAULT_LANG, "cmd_usage_note"))
        return
    if len(rest) > NOTE_MAX:
        await message.answer(t(DEFAULT_LANG, "cmd_note_too_long"))
        return
    clear = rest == "-"
    await _reply(message, vid, api.patch_note(message.from_user.id, vid, None if clear else rest),
                 lambda _: t(DEFAULT_LANG, "cmd_note_cleared" if clear else "cmd_note_set", id=vid))


@router.message(Command("delete"))
async def on_delete(message: Message, command: CommandObject, api: ApiClient) -> None:
    if not is_allowed(message):
        return
    vid, rest = _split(command)
    if not vid:
        await message.answer(t(DEFAULT_LANG, "cmd_usage_delete"))
        return
    tg = message.from_user.id
    # The confirmation keeps no state: the second step is a new command.
    if rest.casefold() == t(DEFAULT_LANG, "cmd_delete_confirm_word"):
        await _reply(message, vid, api.delete_video(tg, vid), lambda _: t(DEFAULT_LANG, "cmd_deleted", id=vid))
        return

    def confirm(v: dict) -> str:
        label = v.get("title") or v.get("ai_summary")
        what = Raw(f": «{esc(label[:60] + '…' * (len(label) > 60))}»") if label else Raw("")
        n = len(v.get("ai_tags") or []) + len(v.get("user_tags") or [])
        return t(DEFAULT_LANG, "cmd_delete_confirm", id=vid, what=what, tags=n, note=Raw(t(DEFAULT_LANG, "cmd_delete_note_mark") if v.get("user_note") else ""))

    await _reply(message, vid, api.get_video(tg, vid), confirm)


@router.message(Command("retry"))
async def on_retry(message: Message, command: CommandObject, api: ApiClient) -> None:
    if not is_allowed(message):
        return
    vid, _ = _split(command)
    if not vid:
        await message.answer(t(DEFAULT_LANG, "cmd_usage_retry"))
        return
    await _reply(message, vid, api.retry_video(message.from_user.id, vid), lambda _: t(DEFAULT_LANG, "cmd_retried", id=vid))
