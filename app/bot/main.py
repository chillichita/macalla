import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import BotCommand

from redis.asyncio import Redis

from app.bot import callbacks, events
from app.bot.access import AccessMiddleware
from app.bot.store import Store
from app.bot.api_client import ApiClient
from app.bot import commands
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
    dp = Dispatcher(storage=RedisStorage.from_url(settings.redis_url))  # FSM: screen state and wait modes survive restarts
    dp.update.outer_middleware(AccessMiddleware())
    dp.include_router(callbacks.router)  # first: a message in a wait mode must not reach the link intake
    dp.include_router(commands.router)  # before handlers.router: its F.text would swallow the commands
    dp.include_router(router)
    r = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=30)  # redis-py 8 defaults to 5 s = the XREADGROUP BLOCK
    store = Store(r)
    dp["api"], dp["store"] = api, store
    try:
        await bot.set_my_commands([BotCommand(command="start", description="Главная"),
                                   BotCommand(command="search", description="Найти ролик"),
                                   BotCommand(command="archive", description="Открыть архив")])
    except Exception as e:  # the menu is cosmetic
        log.warning("set_my_commands failed: %s", type(e).__name__)
    tasks = [asyncio.create_task(events.consume(bot, api, r, store=store)), asyncio.create_task(events.sweep_loop(bot, api, store=store))]
    try:
        await dp.start_polling(bot)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await r.aclose()
        await dp.storage.close()
        await api.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
