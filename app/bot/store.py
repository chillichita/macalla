from app.config import settings

# A batch task that dies leaves its keys for at most this long, then the sweep sends plain cards.
BATCH_TTL = 3600


class Store:
    def __init__(self, redis):
        self._r = redis

    # The finished card later replaces the message recorded here.
    async def set_msg(self, video_id: int, chat_id: int, message_id: int) -> None:
        await self._r.set(f"macalla:bot:msg:{video_id}", f"{chat_id}:{message_id}", ex=settings.bot_msg_ttl)

    async def get_msg(self, video_id: int) -> tuple[int, int] | None:
        raw = await self._r.get(f"macalla:bot:msg:{video_id}")
        try:
            chat, msg = str(raw).split(":")
            return int(chat), int(msg)
        except (TypeError, ValueError):
            return None

    async def set_batch(self, video_id: int) -> None:
        await self._r.set(f"macalla:bot:batch:{video_id}", "1", ex=BATCH_TTL)

    async def in_batch(self, video_id: int) -> bool:
        return bool(await self._r.exists(f"macalla:bot:batch:{video_id}"))

    async def end_batch(self, video_id: int) -> None:
        await self._r.delete(f"macalla:bot:batch:{video_id}")
