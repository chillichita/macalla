from aiogram import BaseMiddleware

from app.config import settings


# Strangers and group chats get no reply at all, to messages and callbacks alike.
class AccessMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user, chat = data.get("event_from_user"), data.get("event_chat")
        if user is None or chat is None or chat.type != "private" or user.id not in settings.allowed_user_ids:
            return None
        return await handler(event, data)
