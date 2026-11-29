"""Screens that a button and a command open in the same way."""

from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, Message

from app.bot import modes, ui
from app.bot.messages import DEFAULT_LANG, t

# screen is the (chat, message) that a button turns into the new screen; a command has none and gets a new message.
Screen = tuple[int, int] | None


async def _show(message: Message, bot, screen: Screen, text: str, markup) -> tuple[int, int]:
    if screen:
        await ui.edit(bot, *screen, text, markup)
        return screen
    sent = await message.answer(text, reply_markup=markup)
    return sent.chat.id, sent.message_id


async def open_find(message: Message, state: FSMContext, bot) -> None:
    await modes.cancel_input(bot, state)
    # The bottom keyboard is sent again, so that the hint of the input field stays current.
    await message.answer(ui.find_text(), reply_markup=ui.reply_kb())


async def open_note(message: Message, bot, state: FSMContext, v: dict, screen: Screen = None) -> None:
    """Show the note screen, or ask for the text at once when there is no note yet."""
    vid = v["id"]
    if not v.get("user_note"):
        if screen:
            await ui.remember_view(state, vid, *screen, "card")
        await modes.start_input(message, bot, state, "note", vid, "note_ask", screen)
        return
    chat, msg = await _show(message, bot, screen, ui.note_text(v), ui.note_kb(v))
    await ui.remember_view(state, vid, chat, msg, "note")
    if ui.note_overflows(v):
        document = BufferedInputFile(v["user_note"].encode(), filename=f"note-{vid}.txt")
        await message.answer_document(document, caption=t(DEFAULT_LANG, "note_caption", id=vid), reply_markup=ui.video_kb(vid))


async def open_tags(message: Message, bot, state: FSMContext, v: dict, screen: Screen = None) -> None:
    await state.update_data(tags={"vid": v["id"], "names": ui.tag_names(v)})
    await _show(message, bot, screen, ui.tags_text(v), ui.tags_kb(v))


async def open_delete(message: Message, bot, v: dict, screen: Screen = None) -> None:
    await _show(message, bot, screen, ui.delete_text(v), ui.delete_kb(v["id"]))
