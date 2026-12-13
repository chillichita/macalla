import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage
from redis.asyncio import Redis

from app.bot import callbacks, commands, deferred, events, modes, voice
from app.bot.access import AccessMiddleware
from app.bot.api_client import ApiClient
from app.bot.handlers import router
from app.bot.language import LanguageMiddleware, menu
from app.bot.messages import DEFAULT_LANG
from app.bot.store import Store
from app.config import settings
from app.shared.logs import setup_logging

log = logging.getLogger("macalla.bot")


async def set_menu(bot) -> None:
    try:
        # The menu of a chat that has not written yet; each user then gets one of their own.
        await bot.set_my_commands(menu(DEFAULT_LANG))
    except Exception as e:
        log.warning("set_my_commands failed: %s", type(e).__name__)


async def main() -> None:
    setup_logging()
    if not settings.telegram_bot_token:
        log.error("TELEGRAM_BOT_TOKEN is empty")
        raise SystemExit(1)
    if not settings.allowed_user_ids or not settings.api_key:
        log.warning("ALLOWED_USER_IDS or API_KEY is empty: the bot will ignore everyone or fail on every request")
    bot = Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    api = ApiClient(settings.api_url, settings.api_key)
    # Redis FSM storage keeps the screen state and wait modes across restarts.
    dp = Dispatcher(storage=RedisStorage.from_url(settings.redis_url))
    dp.update.outer_middleware(AccessMiddleware())
    # After the access check, so that a stranger costs no request.
    dp.update.outer_middleware(LanguageMiddleware())
    dp.include_router(callbacks.router)
    # Include modes before the other message routers, so that a message in a wait mode never reaches the link intake.
    dp.include_router(modes.router)
    # Include commands before handlers, whose F.text filter would swallow them.
    dp.include_router(commands.router)
    dp.include_router(router)
    # The socket timeout must exceed the 5 s XREADGROUP block, and redis-py 8 defaults to 5 s.
    r = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=30)
    store = Store(r)
    dp["api"], dp["store"] = api, store
    await set_menu(bot)
    # Before polling, so that no voice message of this run is touched.
    await voice.close_interrupted(bot, store)
    tasks = [asyncio.create_task(events.consume(bot, api, r, store=store)), asyncio.create_task(events.sweep_loop(bot, api, store=store)),
             asyncio.create_task(deferred.drain(bot, api, store))]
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
