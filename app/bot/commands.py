import re

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot import actions, language, modes, ui
from app.bot.api_client import ApiClient
from app.bot.handlers import is_allowed
from app.bot.messages import (
    can_retry,
    card_text,
    lang,
    t,
)
from app.shared.schemas import ASK_MAX

router = Router()


def parse_id(arg: str | None) -> int | None:
    # Match ASCII digits only, because \d would accept other scripts.
    m = re.fullmatch(r"[0-9]{1,9}", (arg or "").strip())
    return int(m.group()) or None if m else None


def _split(command: CommandObject) -> tuple[int | None, str]:
    parts = (command.args or "").split(None, 1) + ["", ""]
    return parse_id(parts[0]), parts[1].strip()


@router.message(Command("search"))
async def on_search(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext) -> None:
    if not is_allowed(message):
        return
    q = (command.args or "").strip()
    if not q:
        await ui.guard(message, actions.open_find(message, state, bot))
        return
    await ui.guard(message, modes.open_results(message, api, state, bot, q[: ASK_MAX + 1]))


@router.message(Command("ask"))
async def on_ask(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext) -> None:
    if is_allowed(message):
        question = (command.args or "").strip()
        await ui.guard(message, actions.open_ask(message, api, bot, state, message.from_user.id, question))


@router.message(Command("language"))
async def on_language(message: Message, api: ApiClient) -> None:
    if is_allowed(message):
        await ui.guard(message, language.show(message, api))


@router.message(F.text.in_(ui.MENU_FIND))
async def on_find(message: Message, bot, state: FSMContext) -> None:
    if is_allowed(message):
        await ui.guard(message, actions.open_find(message, state, bot))


@router.message(Command("archive"))
@router.message(F.text.in_(ui.MENU_ARCHIVE))
async def on_archive(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    if is_allowed(message):
        await ui.guard(message, modes.open_results(message, api, state, bot, None))


@router.message(Command("tags"))
@router.message(F.text.in_(ui.MENU_TAGS))
async def on_tags(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    if is_allowed(message):
        await ui.guard(message, modes.open_tag_index(message, api, state, bot))


@router.message(Command("errors"))
async def on_errors(message: Message, api: ApiClient, bot, state: FSMContext) -> None:
    if is_allowed(message):
        await ui.guard(message, modes.open_results(message, api, state, bot, None, errors=True))


async def _by_number(message: Message, command: CommandObject, api: ApiClient, bot, state: FSMContext, hint: str, act,
                     errors: bool = False) -> None:
    """Run act(video id, extra text), or without a valid id open the list to pick the video there."""
    if not is_allowed(message):
        return
    vid, rest = _split(command)
    if vid:
        await ui.guard(message, act(vid, rest), vid)
    else:
        results = modes.open_results(message, api, state, bot, None, hint=t(lang(), hint), errors=errors)
        await ui.guard(message, results)


async def _open_editable(message: Message, api: ApiClient, vid: int, rest: str, show) -> None:
    v = await api.get_video(message.from_user.id, vid)
    if problem := ui.not_ready(v):
        await message.answer(problem, reply_markup=ui.video_kb(vid))
        return
    if rest:
        await message.answer(t(lang(), "cmd_text_ignored"))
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
            await message.answer(t(lang(), "cmd_not_retryable", id=vid), reply_markup=ui.video_kb(vid))
        # The API accepts a retry of a video that is over the limits, so the bot refuses it here.
        elif not can_retry(v):
            lead = t(lang(), "retry_refused", id=vid)
            await message.answer(card_text(lang(), v, lead=lead), reply_markup=ui.card_kb(v))
        else:
            await api.retry_video(tg, vid)
            await store.forget_msg(message.chat.id, vid)
            sent = await message.answer(t(lang(), "accepted", id=vid))
            # The finished card replaces this message, not an older one.
            await store.set_msg(vid, sent.chat.id, sent.message_id)

    await _by_number(message, command, api, bot, state, "hint_retry", act, errors=True)
