import json

from app.config import settings

# A batch task that dies leaves its keys for at most this long, then the sweep sends plain cards.
BATCH_TTL = 3600
# A replaced note can be returned for this long.
PREV_NOTE_TTL = 86400


class Store:
    def __init__(self, redis):
        self._r = redis

    # The finished card later replaces the message recorded here.
    async def set_msg(self, video_id: int, chat_id: int, message_id: int, back: bool = False) -> None:
        """back marks a message that showed results, so that the finished card keeps the way back to them."""
        value = f"{chat_id}:{message_id}" + (":back" if back else "")
        await self._r.set(f"macalla:bot:msg:{video_id}", value, ex=settings.bot_msg_ttl)

    async def get_msg(self, video_id: int) -> tuple[int, int] | None:
        raw = await self._r.get(f"macalla:bot:msg:{video_id}")
        try:
            chat, msg = str(raw).removesuffix(":back").split(":")
            return int(chat), int(msg)
        except (TypeError, ValueError):
            return None

    async def msg_has_back(self, video_id: int) -> bool:
        return str(await self._r.get(f"macalla:bot:msg:{video_id}")).endswith(":back")

    # A new attempt must not write its stages into the message of an earlier one.
    async def forget_msg(self, video_id: int) -> None:
        await self._r.delete(f"macalla:bot:msg:{video_id}")

    async def set_batch(self, video_id: int) -> None:
        await self._r.set(f"macalla:bot:batch:{video_id}", "1", ex=BATCH_TTL)

    async def in_batch(self, video_id: int) -> bool:
        return bool(await self._r.exists(f"macalla:bot:batch:{video_id}"))

    async def end_batch(self, video_id: int) -> None:
        await self._r.delete(f"macalla:bot:batch:{video_id}")

    async def set_prev_note(self, telegram_id: int, video_id: int, note: str | None) -> int:
        """Keep the one note that was just replaced and return its version, which an old button no longer matches."""
        ver = int(await self._r.incr("macalla:bot:prev:ver"))
        value = json.dumps({"note": note, "ver": ver}, ensure_ascii=False)
        await self._r.set(f"macalla:bot:prev:{telegram_id}:{video_id}", value, ex=PREV_NOTE_TTL)
        return ver

    async def get_prev_note(self, telegram_id: int, video_id: int) -> dict | None:
        raw = await self._r.get(f"macalla:bot:prev:{telegram_id}:{video_id}")
        try:
            data = json.loads(raw)
            return {"note": data["note"], "ver": int(data["ver"])}
        except (TypeError, ValueError, KeyError):
            return None
