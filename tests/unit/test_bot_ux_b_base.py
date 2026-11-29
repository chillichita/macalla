"""Fakes shared by the test_bot_ux_b_* files: an API that filters by status and a chat that knows the new commands."""

from aiogram.dispatcher.event.bases import SkipHandler
from bot_support import ALLOWED

from unit.test_bot_ux_a_base import Api, World, rows, run, video

ALL = ["• Все", "В обработке", "Ошибки"]
ERRORS = ["Все", "В обработке", "• Ошибки"]
BACK = ["◀ К результатам"]
ARCHIVE = ["Архив"]
NEXT = "Ещё ▶"
PREV = "◀ Раньше"
UNAVAILABLE = "❗ Сервис временно недоступен. Повторите через пару минут."


class BApi(Api):
    """Record what each list and search asked for: (telegram_id, offset, status) and (telegram_id, q, offset)."""

    def __init__(self, *videos, owner=ALLOWED):
        super().__init__(*videos, owner=owner)
        self.listed: list[tuple] = []
        self.searched: list[tuple] = []

    async def list_videos(self, tg, limit=10, offset=0, status=None):
        self.listed.append((tg, offset, status))
        await self._call("list_videos", tg)
        found = [v for v in self.videos.values() if status is None or v["status"] == status]
        return self._page(tg, found, limit, offset)

    async def search(self, tg, q, limit=10, offset=0):
        self.searched.append((tg, q, offset))
        return await super().search(tg, q, limit, offset)


class B(World):
    def __init__(self, *videos, uid=ALLOWED):
        super().__init__(*videos, uid=uid)
        self.api = BApi(*videos, owner=uid)

    async def acommand(self, name, args=None):
        if name not in ("archive", "errors"):
            return await super().acommand(name, args)
        from app.bot import commands, modes

        message, start = self.message(f"/{name}"), len(self.chat.new)
        if await self.state.get_state() is not None:
            try:
                await modes.on_command_in_mode(message, self.bot, self.state)
            except SkipHandler:
                pass
        handler = commands.on_errors if name == "errors" else commands.on_archive
        await handler(message, self.api, self.bot, self.state)
        return self.chat.new[start:]

    def show(self, name, args=None):
        """Run a command and return the last message it sent."""
        return self.command(name, args)[-1]

    def labels(self, on) -> list[str]:
        return [label for row in rows(self.chat.msgs[on].markup) for label in row]

    def results_state(self) -> dict:
        return run(self.state.get_data())["search"]


def numbered(n, start=1, **over) -> list[dict]:
    return [video(i, title=f"видео {i}", **over) for i in range(start, start + n)]


def failed(i=4, **over) -> dict:
    return video(i, **{"status": "error", "error_reason": "llm_error", **over})
