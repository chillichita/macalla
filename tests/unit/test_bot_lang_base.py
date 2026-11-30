"""The bot of test_bot_voice_base with stored languages, a menu per chat and users that have a Telegram language."""

import contextvars
import re
from contextlib import contextmanager
from types import SimpleNamespace

from aiogram.methods import SendMessage, SetMyCommands
from aiogram.types import (
    BotCommandScopeChat,
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from bot_support import ALLOWED

from unit import test_bot_ask_base as ask_base
from unit import test_bot_voice_base as voice_base
from unit.test_bot_ux_a_base import Msg, buttons, lines, plain

COMMANDS = ("start", "search", "ask", "archive", "tags", "errors", "note", "tag", "delete", "retry", "help",
            "language")
RU_BUTTON, UK_BUTTON = "Бот: Русский", "Бот: Українська"
RU_SUMMARY, UK_SUMMARY = "Резюме: Русский", "Резюме: Українська"
# These letters exist in Russian and not in Ukrainian.
RUSSIAN_LETTERS = re.compile("[ыэъёЫЭЪЁ]")


def table(lang: str) -> dict:
    from app.bot.messages import MESSAGES

    return MESSAGES[lang]


def tr(lang: str, key: str, **kw) -> str:
    from app.bot.messages import t

    return t(lang, key, **kw)


def said(lang: str, key: str, **kw) -> list[str]:
    """Return the lines the user reads when the bot says this text."""
    return lines(tr(lang, key, **kw))


def label(lang: str, key: str, **kw) -> str:
    return plain(tr(lang, key, **kw))


def plural_of(lang: str, n: int, key: str) -> str:
    from app.bot.messages import plural

    return plural(n, table(lang)[key])


def in_lang(code: str, fn):
    """Call fn with this language set, without leaving it set for the next test."""
    from app.bot import messages

    def go():
        messages.use_lang(code)
        try:
            return fn()
        finally:
            messages.use_lang("ru")

    return contextvars.copy_context().run(go)


def ukrainian(ru_line: str) -> set[str]:
    """Return the Ukrainian lines that stand where this line stands in the Russian texts."""
    ru, uk = table("ru"), table("uk")
    found = {
        theirs
        for key, text in ru.items() if len(lines(text)) == len(lines(uk[key]))
        for ours, theirs in zip(lines(text), lines(uk[key])) if ours == ru_line
    }
    assert found, f"no Russian text with the line {ru_line!r}"
    return found


def russian_left(texts) -> list[str]:
    """Return the shown lines that are still Russian."""
    fixed = {lang: {x for v in table(lang).values() for x in lines(v) if "{" not in x} for lang in ("ru", "uk")}
    only_russian = fixed["ru"] - fixed["uk"]
    return [x for text in texts for x in lines(text) if x in only_russian or RUSSIAN_LETTERS.search(x)]


class LangApi(voice_base.VoiceApi):
    """The settings endpoints; a user without stored settings has chosen nothing yet."""

    def __init__(self, *videos, owner=ALLOWED):
        super().__init__(*videos, owner=owner)
        self.stored: dict[int, dict] = {}
        # Entries are (telegram_id, fields) of accepted changes, and telegram ids of reads.
        self.patches: list[tuple] = []
        self.reads: list[int] = []

    def store_languages(self, tg, language, summary_language):
        self.stored[tg] = {"language": language, "summary_language": summary_language}

    def saved(self, tg=ALLOWED) -> tuple:
        s = self._settings(tg)
        return s["language"], s["summary_language"]

    def _settings(self, tg) -> dict:
        return {"language": None, "summary_language": None, **self.stored.get(tg, {})}

    async def get_settings(self, telegram_id):
        self.reads.append(telegram_id)
        await self._call("get_settings", telegram_id)
        return self._settings(telegram_id)

    async def patch_settings(self, telegram_id, **fields):
        await self._call("patch_settings", telegram_id)
        assert fields and set(fields) <= {"language", "summary_language"}, fields
        assert set(fields.values()) <= {"ru", "uk"}, fields
        self.patches.append((telegram_id, fields))
        self.stored[telegram_id] = {**self._settings(telegram_id), **fields}
        return self._settings(telegram_id)


class LangTelegram(voice_base.VoiceTelegram):
    def __init__(self):
        super().__init__()
        # Entries are (chat_id, language_code, [(command, description)]) of the menus set for one chat.
        self.chat_menus: list[tuple] = []
        # Message id -> chat id of every sent message.
        self.chats: dict[int, int] = {}
        self.menu_error: Exception | None = None

    async def request(self, bot, method, timeout=None):
        if isinstance(method, SetMyCommands) and isinstance(method.scope, BotCommandScopeChat):
            if self.menu_error:
                raise self.menu_error
            commands = [(c.command, c.description) for c in method.commands]
            self.chat_menus.append((int(method.scope.chat_id), method.language_code, commands))
            return True
        result = await super().request(bot, method, timeout)
        if isinstance(method, SendMessage):
            self.chats[result.message_id] = method.chat_id
        return result


@contextmanager
def lang_harness(monkeypatch, *videos, saved: tuple | None = None, uid=ALLOWED):
    """Run the bot; saved is (language, summary_language) already stored for the user."""
    monkeypatch.setattr(voice_base, "VoiceApi", LangApi)
    monkeypatch.setattr(voice_base, "VoiceTelegram", LangTelegram)
    with voice_base.voice_harness(monkeypatch, *videos, uid=uid) as h:
        if saved:
            h.api.store_languages(uid, *saved)
        yield h


def person(uid: int, code: str | None) -> User:
    return User(id=uid, is_bot=False, first_name="u", language_code=code)


def message_update(h, uid: int, code: str | None, **content) -> Update:
    n = next(h._ids)
    message = Message(message_id=n, date=ask_base.DATE, chat=Chat(id=uid, type="private"),
                      from_user=person(uid, code), **content)
    return Update(update_id=n, message=message)


def send(h, code: str | None = None, uid: int | None = None, **content) -> list:
    """Send a message from a user whose Telegram language is code; return what the bot sent."""
    start = len(h.tg.new)
    h._feed(message_update(h, uid or h.uid, code, **content))
    return h.tg.new[start:]


def say(h, text: str, code: str | None = None, uid: int | None = None) -> list:
    return send(h, code, uid, text=text)


def speak(h, phrase: str, code: str | None = None):
    """Send a voice message recognized as this phrase; return its status message and the messages sent after it."""
    h.api.hears(phrase)
    new = send(h, code, voice=voice_base.voice())
    assert new, "a voice message must be answered"
    return new[0], new[1:]


def press(h, on: int, data: str, code: str | None = None):
    """Press a button that carries this callback data under message on."""
    n, start, answered = next(h._ids), len(h.tg.new), len(h.tg.toasts)
    message = Message(message_id=on, date=ask_base.DATE, chat=Chat(id=h.uid, type="private"),
                      from_user=User(id=1, is_bot=True, first_name="b"),
                      text=plain(h.tg.msgs[on].text) or "x", reply_markup=h._inline(on))
    query = CallbackQuery(id=str(n), chat_instance="c", message=message, data=data,
                          from_user=person(h.uid, code))
    h._feed(Update(update_id=n, callback_query=query))
    toasts = h.tg.toasts[answered:]
    assert len(toasts) == 1, "a button press must be answered exactly once"
    return SimpleNamespace(toast=toasts[0], new=h.tg.new[start:])


def tap(h, on: int, text: str, code: str | None = None):
    found = [b for b in buttons(h._inline(on)) if b.text == text]
    assert found, f"no button {text!r} on message {on}: {h.rows(on)}"
    return press(h, on, found[0].callback_data, code)


def old_button(h, data: str, text: str = "old", on: int = 60) -> int:
    """Put into the chat a message left by an earlier run, with one button."""
    markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, callback_data=data)]])
    h.tg.msgs[on] = Msg(on, "old", markup)
    return on


def visible(h, messages) -> list[str]:
    """Return every text these messages have shown, their button labels included."""
    return [x for m in messages for x in (m.sent, h.tg.msgs[m.id].text, *h.labels(m.id))]
