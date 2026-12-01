import asyncio
import logging
import signal
import sys
from datetime import timedelta

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import BotCommand, BotCommandScopeAllChatAdministrators, BotCommandScopeAllPrivateChats
from aiohttp import web
from redis.asyncio import Redis

from app.config import check_settings, settings
from app.db.session import engine, session_factory
from app.handlers import build_router
from app.middlewares.db import DbSessionMiddleware
from app.middlewares.serial import PerUserSerialMiddleware
from app.middlewares.throttling import ThrottlingMiddleware
from app.middlewares.user import UserMiddleware
from app.redis_client import set_redis
from app.scheduler.reminders import run_forever
from app.services.broadcast import recover_interrupted
from app.services.seed import seed_defaults
from app.services.storage import active_channels, seed_from_env as seed_storage_from_env
from app.web import build_web_app

log = logging.getLogger("kinobot")


def build_dispatcher(redis: Redis) -> Dispatcher:
    set_redis(redis)
    # FSM holati 7 kundan keyin o'chadi (tashlab ketilgan jarayonlar Redisda abadiy qolmasin)
    dp = Dispatcher(storage=RedisStorage(redis, state_ttl=timedelta(days=7), data_ttl=timedelta(days=7)))
    # Tartib muhim: throttling → har foydalanuvchi navbat bilan → DB sessiya → foydalanuvchi/ban
    dp.update.outer_middleware(ThrottlingMiddleware(redis, settings.throttle_limit))
    dp.update.outer_middleware(PerUserSerialMiddleware())
    dp.update.outer_middleware(DbSessionMiddleware(session_factory))
    dp.update.outer_middleware(UserMiddleware(redis))
    dp.include_router(build_router())
    return dp


async def setup_commands(bot: Bot) -> None:
    """Telegram «/» menyusi: shaxsiy chatda /start, guruhda (faqat guruh adminlariga) /cheklar."""
    try:
        await bot.set_my_commands(
            [BotCommand(command="start", description="Boshlash / Начать")], scope=BotCommandScopeAllPrivateChats()
        )
        await bot.set_my_commands(
            [BotCommand(command="cheklar", description="Shu guruhni cheklar guruhi qilish")],
            scope=BotCommandScopeAllChatAdministrators(),
        )
    except Exception as e:  # noqa: BLE001 — menyu bo'lmasa ham bot ishlayveradi
        log.warning("Buyruqlar menyusini o'rnatib bo'lmadi: %s", e)


async def set_webhook_with_retry(bot: Bot, allowed: list[str], attempts: int = 6) -> None:
    """Telegram vaqtincha javob bermasa, darhol yiqilmasdan bir necha marta urinadi."""
    for i in range(1, attempts + 1):
        try:
            await bot.set_webhook(
                settings.webhook_url, secret_token=settings.webhook_secret, allowed_updates=allowed,
                drop_pending_updates=False,
            )
            return
        except Exception as e:  # noqa: BLE001
            if i == attempts:
                raise
            delay = min(2 ** i, 30)
            log.warning("Webhook o'rnatilmadi (%s). %s soniyadan keyin qayta uriniladi (%s/%s)", e, delay, i, attempts)
            await asyncio.sleep(delay)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)  # har bir update uchun INFO yozmasin

    errors, warnings = check_settings(settings)
    for w in warnings:
        log.warning("Sozlama: %s", w)
    if errors:
        for e in errors:
            log.error("Sozlama xatosi: %s", e)
        sys.exit(1)

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    redis = Redis.from_url(settings.redis_url)
    dp = build_dispatcher(redis)
    allowed = dp.resolve_used_update_types()
    webhook_mode = settings.bot_mode == "webhook"

    # access_log=None: aiohttp har so'rovni yozadi, webhook manzili esa WEBHOOK_SECRET ning o'zi —
    # uni logga tushirmaslik kerak (healthcheck ham har 30 soniyada log to'ldirib turardi)
    runner = web.AppRunner(build_web_app(bot, dp, webhook_mode), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8080).start()
    log.info("Veb-server 8080 portda ishga tushdi (rejim: %s)", settings.bot_mode)
    await seed_defaults()
    await seed_storage_from_env(bot)
    interrupted = await recover_interrupted()
    if interrupted:
        log.warning("Qayta ishga tushishdan oldin to'xtab qolgan %s ta broadcast bekor qilindi", interrupted)
    async with session_factory() as session:
        if not await active_channels(session):
            log.warning("Storage kanal yo'q: «🎬 Kinolar → 🗄 Storage kanallar» bo'limida qo'shing (videolarni saqlash uchun)")
    await setup_commands(bot)
    reminders_task = asyncio.create_task(run_forever(bot))

    try:
        if webhook_mode:
            await set_webhook_with_retry(bot, allowed)
            log.info("Webhook o'rnatildi: %s", settings.webhook_base_url)
            stop = asyncio.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):  # docker stop: toza to'xtash
                asyncio.get_running_loop().add_signal_handler(sig, stop.set)
            await stop.wait()
        else:
            await bot.delete_webhook(drop_pending_updates=False)
            await dp.start_polling(bot, allowed_updates=allowed, handle_signals=True)
    finally:
        reminders_task.cancel()
        await runner.cleanup()
        await bot.session.close()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
