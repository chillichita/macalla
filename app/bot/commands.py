import re

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import actions, modes, ui
from app.bot.api_client import ApiClient
from app.bot.handlers import is_allowed
from app.bot.messages import DEFAULT_LANG, can_retry, card_text, cut, esc, t, tg_len

router = Router()

LIST_LIMIT, LIST_MAX = 10, 4096


def parse_id(arg: str | None) -> int | None:
    # Match ASCII digits only, because \d would accept other scripts.
    m = re.fullmatch(r"[0-9]{1,9}", (arg or "").strip())
    return int(m.group()) or None if m else None


def list_text(lang: str | None, data: dict) -> str:
    items = data.get("items") or []
    if not items:
        return t(lang, "cmd_empty_search")
    for div in (1, 2, 4, 8, 16):
        lines = []
        for v in items:
            line = f"#{v['id']} {'✅' if v.get('status') == 'done' else '❗' if v.get('status') == 'error' else '⏳'}"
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


def _split(command: CommandObject) -> tuple[int | None, str]:
    parts = (command.args or "").split(None, 1) + ["", ""]
    return parse_id(parts[0]), parts[1].strip()


@router.message(Command("search"))
async def on_search(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext) -> None:
    if not is_allowed(message):
        return
    q = (command.args or "").strip()
    if not q:
        await modes.end_mode(state)
        await modes.open_find(message, state, bot)
        return
    await ui.guard(message, modes.open_results(message, api, state, bot, q[:200]))


@router.message(Command("archive"))
async def on_archive(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    if is_allowed(message):
        await ui.guard(message, modes.open_results(message, api, state, bot, None))


@router.message(Command("list"))
async def on_list(message: Message, api: ApiClient) -> None:
    if not is_allowed(message):
        return

    async def answer() -> None:
        data = await api.list_videos(message.from_user.id, LIST_LIMIT)
        await message.answer(list_text(DEFAULT_LANG, data) if data.get("items") else t(DEFAULT_LANG, "cmd_empty_list"))

    await ui.guard(message, answer())


async def _by_number(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext, hint: str, act) -> None:
    """Run act(video id, extra text), or without a valid id open the archive to pick the video there."""
    if not is_allowed(message):
        return
    vid, rest = _split(command)
    if vid:
        await ui.guard(message, act(vid, rest), vid)
    else:
        await ui.guard(message, modes.open_results(message, api, state, bot, None, hint=t(DEFAULT_LANG, hint)))


async def _open_editable(message: Message, api: ApiClient, vid: int, rest: str, show) -> None:
    v = await api.get_video(message.from_user.id, vid)
    if problem := ui.not_ready(v):
        await message.answer(problem)
        return
    if rest:
        await message.answer(t(DEFAULT_LANG, "cmd_text_ignored"))
    await show(v)


@router.message(Command("note"))
async def on_note(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext, store) -> None:
    await _by_number(message, command, api, bot, state, "hint_note", lambda vid, rest: _open_editable(
        message, api, vid, rest, lambda v: actions.open_note(message, bot, state, v)))


@router.message(Command("tag"))
async def on_tag(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext, store) -> None:
    await _by_number(message, command, api, bot, state, "hint_tag", lambda vid, rest: _open_editable(
        message, api, vid, rest, lambda v: actions.open_tags(message, bot, state, v)))


@router.message(Command("delete"))
async def on_delete(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext, store) -> None:
    async def act(vid: int, _: str) -> None:
        await actions.open_delete(message, bot, await api.get_video(message.from_user.id, vid))

    await _by_number(message, command, api, bot, state, "hint_delete", act)


@router.message(Command("retry"))
async def on_retry(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext, store) -> None:
    async def act(vid: int, _: str) -> None:
        tg = message.from_user.id
        v = await api.get_video(tg, vid)
        if v.get("status") != "error":
            await message.answer(t(DEFAULT_LANG, "cmd_not_retryable", id=vid))
        # The API accepts a retry of a video that is over the limits, so the bot refuses it here.
        elif not can_retry(v):
            await message.answer(card_text(DEFAULT_LANG, v), reply_markup=ui.card_kb(v))
        else:
            await api.retry_video(tg, vid)
            sent = await message.answer(t(DEFAULT_LANG, "accepted", id=vid))
            # The finished card replaces this message, not an older one.
            await store.set_msg(vid, sent.chat.id, sent.message_id)

    await _by_number(message, command, api, bot, state, "hint_retry", act)
