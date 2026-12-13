"""The bot of test_bot_ask_base with voice messages: fake downloads and recognition, for the test_bot_voice_* files."""

import asyncio
import sys
from contextlib import contextmanager

from aiogram.methods import GetFile
from aiogram.types import File, Voice
from bot_support import ALLOWED

from unit import test_bot_ask_base as base
from unit.test_bot_ux_a_base import lines

AUDIO = b"OggS-bot-voice-audio"
WORKING = "⏳ Распознаю голосовое…"
WHAT = "Что сделать?"
ASK = "Спросить архив"
FIND = "Найти"
SAVE = "Сохранить"
CANCEL = "Отмена"
CHOICE_ROWS = [[ASK, FIND], [CANCEL]]
SAVE_ROWS = [[SAVE, CANCEL]]
CANCELLED = "Отменено."
STALE = "❗ Эти кнопки устарели. Пришлите голосовое ещё раз."
TOO_LONG = "❗ Голосовое длиннее 30 секунд. Запишите короче или напишите текстом."
TOO_BIG = "❗ Голосовое слишком большое. Запишите короче или напишите текстом."
LIMIT = "❗ Лимит: 20 голосовых в час. Следующее можно отправить через 15 мин. Пока напишите текстом."
UNCLEAR = "❗ Не удалось разобрать речь. Запишите ещё раз или напишите текстом."
FAILED = "❗ Не получилось распознать. Пришлите голосовое ещё раз через минуту или напишите текстом."
HINT = "Я понимаю ссылки TikTok и Instagram, слова для поиска и голосовые. Пришлите ссылку, напишите или скажите слово."
REPEAT_FIND = "Скажите ещё раз, что найти."
REPEAT_ASK = "Скажите ещё раз, что спросить."


def recognized(phrase: str) -> str:
    return f"Распознано: «{phrase}»"


def done(text: str) -> dict:
    return {"status": "done", "text": text}


PENDING = {"status": "pending", "text": None}


class VoiceApi(base.AskApi):
    """Each poll takes the next of voice_replies, and the last one repeats."""

    def __init__(self, *videos, owner=ALLOWED):
        super().__init__(*videos, owner=owner)
        # voices holds (telegram_id, audio) of accepted voices, voice_polls holds (telegram_id, voice_id).
        self.voices: list[tuple] = []
        self.voice_polls: list[tuple] = []
        self.voice_replies = [done("борщ со свёклой")]

    async def post_voice(self, tg, audio):
        await self._call("post_voice", tg)
        self.voices.append((tg, audio.read() if hasattr(audio, "read") else bytes(audio)))
        return {"id": f"v{len(self.voices)}"}

    async def get_voice(self, tg, voice_id):
        self.voice_polls.append((tg, voice_id))
        await self._call("get_voice", tg, voice_id)
        current = self.voice_replies.pop(0) if len(self.voice_replies) > 1 else self.voice_replies[0]
        return dict(current)

    def hears(self, phrase: str):
        self.voice_replies = [done(phrase)]


class VoiceTelegram(base.Telegram):
    def __init__(self):
        super().__init__()
        # The file ids the bot asked to download.
        self.downloads: list[str] = []
        self.get_file_error: Exception | None = None
        self.stream_error: Exception | None = None

    async def request(self, bot, method, timeout=None):
        if isinstance(method, GetFile):
            self.downloads.append(method.file_id)
            if self.get_file_error:
                raise self.get_file_error
            return File(file_id=method.file_id, file_unique_id="u", file_size=len(AUDIO), file_path="voice/1.oga")
        return await super().request(bot, method, timeout)

    async def stream(self, url, *args, **kwargs):
        if self.stream_error:
            raise self.stream_error
        yield AUDIO


class VoiceKv(base.Kv):
    async def getdel(self, name):
        return self.data.pop(name, None)

    async def sadd(self, name, *values):
        self.data.setdefault(name, set()).update(values)

    async def srem(self, name, *values):
        self.data.get(name, set()).difference_update(values)

    async def smembers(self, name):
        return set(self.data.get(name, set()))


@contextmanager
def voice_harness(monkeypatch, *videos, uid=ALLOWED):
    kv = VoiceKv()
    monkeypatch.setattr(base, "AskApi", VoiceApi)
    monkeypatch.setattr(base, "Telegram", VoiceTelegram)
    monkeypatch.setattr(base, "Kv", lambda: kv)
    with base.harness(monkeypatch, *videos, uid=uid) as h:
        h.kv = kv
        h.bot.session.stream_content = h.tg.stream
        module = sys.modules.get("app.bot.voice")
        if module is not None and getattr(module, "sleep", None) is base.REAL_SLEEP:
            monkeypatch.setattr(module, "sleep", asyncio.sleep)
        yield h


def voice(duration: int = 3, size: int | None = len(AUDIO)) -> Voice:
    return Voice(file_id="voice-1", file_unique_id="u", duration=duration, file_size=size)


def send_voice(h, uid=None, duration: int = 3, size: int | None = len(AUDIO), **extra):
    return h.send(uid, voice=voice(duration, size), **extra)


def speak(h, phrase: str, uid=None):
    """Send a voice message recognized as this phrase; return its status message and the messages sent after it."""
    h.api.hears(phrase)
    new = send_voice(h, uid)
    assert new and lines(new[0].sent) == [WORKING], [m.sent for m in new]
    return new[0], new[1:]


def asked(h) -> list[str]:
    return [question for _, question in h.api.asked]


def queries(h, since: int = 0) -> list[str]:
    return [entry[1] for entry in h.api.searched[since:]]
