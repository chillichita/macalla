"""The user's languages: the choice made on first contact, the command menu of a chat and the /language screen."""

import asyncio
import logging
import weakref

from aiogram import BaseMiddleware
from aiogram.types import BotCommand, BotCommandScopeChat, InlineKeyboardMarkup, Message

from app.bot import ui
from app.bot.api_client import ApiClient
from app.bot.messages import Raw, lang, t, use_lang
from app.shared.schemas import DEFAULT_LANGUAGE, LANGUAGES

log = logging.getLogger("macalla.bot")
MENU_COMMANDS = ("start", "search", "ask", "archive", "tags", "errors", "note", "tag", "delete", "retry", "language", "help")
# The position of a setting is the "v" of its button, the position of a language is the "i".
SETTINGS = ("language", "summary_language")
_BUTTON_KEYS = ("btn_lang_bot", "btn_lang_summary")
_TOASTS = ("toast_lang_bot", "toast_lang_summary")
# Connection of a bot -> chat -> the language of the menu set for it; two bots with one token compare equal.
_menus: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def from_telegram(code: str | None) -> str:
    """Return the language to start with for a Telegram language code."""
    return "ru" if (code or "").split("-")[0].lower() == "ru" else DEFAULT_LANGUAGE


def menu(code: str) -> list[BotCommand]:
    return [BotCommand(command=c, description=t(code, f"menu_{c}")) for c in MENU_COMMANDS]


async def show_menu(bot, chat: int, code: str) -> None:
    """Set the command menu of a private chat, once for each language."""
    chats = _menus.setdefault(bot.session, {})
    if chats.get(chat) == code:
        return
    try:
        # Without a menu of its own the chat would follow the language of the Telegram app.
        await bot.set_my_commands(menu(code), scope=BotCommandScopeChat(chat_id=chat))
    except Exception as e:
        log.warning("chat menu failed: %s", type(e).__name__)
        return
    chats[chat] = code


async def saved(api: ApiClient, tg: int) -> str:
    """Return the interface language for a message the bot sends on its own."""
    return (await api.get_settings(tg)).get("language") or DEFAULT_LANGUAGE


class LanguageMiddleware(BaseMiddleware):
    """Set the language of the update, choosing and saving it from Telegram's on first contact."""

    def __init__(self):
        self._locks: dict[int, asyncio.Lock] = {}

    async def __call__(self, handler, event, data):
        user = data["event_from_user"]
        # Answers may come back in any order, and the parts of a split text must reach their handlers in turn.
        async with self._locks.setdefault(user.id, asyncio.Lock()):
            use_lang(await self._choose(data, user))
        return await handler(event, data)

    async def _choose(self, data: dict, user) -> str:
        code, known = from_telegram(user.language_code), False
        try:
            api = data["api"]
            settings = await api.get_settings(user.id)
            code = settings.get("language") or code
            missing = {k: from_telegram(user.language_code) for k in SETTINGS if not settings.get(k)}
            if missing:
                await api.patch_settings(user.id, **missing)
            known = True
        # The update must still be answered, so an unsaved choice is only used.
        except Exception as e:
            log.warning("settings unavailable: %s", type(e).__name__)
        if known:
            await show_menu(data["bot"], user.id, code)
        return code


def screen(settings: dict) -> tuple[str, InlineKeyboardMarkup]:
    chosen = (settings.get("language") or lang(), settings.get("summary_language") or DEFAULT_LANGUAGE)
    rows = []
    for v, key in enumerate(_BUTTON_KEYS):
        row = []
        for i, code in enumerate(LANGUAGES):
            label = t(lang(), key, name=Raw(t(lang(), f"lang_button_{code}")))
            if code == chosen[v]:
                label = t(lang(), "btn_selected", label=Raw(label))
            row.append(ui.button(label, a="lg", v=v, i=i))
        rows.append(row)
    return t(lang(), "language_screen"), ui.keyboard(*rows)


async def show(message: Message, api: ApiClient) -> None:
    text, markup = screen(await api.get_settings(message.from_user.id))
    await message.answer(text, reply_markup=markup)


async def press(c) -> None:
    """Handle a button of the /language screen; c is the context of the pressed button."""
    code = LANGUAGES[c.cb.i]
    settings = await c.api.patch_settings(c.tg, **{SETTINGS[c.cb.v]: code})
    switched = c.cb.v == 0 and code != lang()
    if c.cb.v == 0:
        use_lang(code)
        await show_menu(c.bot, c.tg, code)
    await c.ack(t(lang(), _TOASTS[c.cb.v]))
    await ui.edit(c.bot, c.chat, c.msg, *screen(settings))
    # The bottom buttons change only when a message brings them.
    if switched:
        await ui.try_answer(c.cq.message, t(lang(), _TOASTS[0]), ui.reply_kb())
