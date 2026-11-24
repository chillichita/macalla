import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from redis.asyncio import Redis

from app.bot import events
from app.bot.api_client import ApiClient
from app.bot.handlers import router
from app.config import settings

log = logging.getLogger("macalla.bot")


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if not settings.telegram_bot_token:
        log.error("TELEGRAM_BOT_TOKEN is empty")
        raise SystemExit(1)
    if not settings.allowed_user_ids or not settings.api_key:
        log.warning("ALLOWED_USER_IDS or API_KEY is empty: the bot will ignore everyone or fail on every request")
    bot = Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    api = ApiClient(settings.api_url, settings.api_key)
    dp = Dispatcher()
    dp.include_router(router)
    dp["api"] = api
    r = Redis.from_url(settings.redis_url, decode_responses=True)
    tasks = [asyncio.create_task(events.consume(bot, api, r)), asyncio.create_task(events.sweep_loop(bot, api))]
    try:
        await dp.start_polling(bot)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await r.aclose()
        await api.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
