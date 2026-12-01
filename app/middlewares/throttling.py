import logging

from aiogram import BaseMiddleware
from aiogram.types import Update
from redis.asyncio import Redis

from app.config import settings
from app.services.bans import auto_ban

log = logging.getLogger("kinobot.throttle")
SPAM_VIOLATIONS = 40   # 1 daqiqada shuncha marta limitdan oshsa — ban
SPAM_BAN_MINUTES = 60
ADMIN_CACHE_KEY = "isadm:{}"   # UserMiddleware adminlarni shu kalit bilan belgilaydi


class ThrottlingMiddleware(BaseMiddleware):
    """Bitta foydalanuvchidan soniyasiga ruxsat etilganidan ko'p so'rovni tashlab yuboradi.

    Adminlarga qo'llanmaydi: ular albom qilib bir nechta video/qismni birdan yuboradi.
    """

    def __init__(self, redis: Redis, limit: int):
        self.redis = redis
        self.limit = limit

    async def _hit(self, key: str, ttl: int) -> int:
        # INCR va EXPIRE bitta tranzaksiyada: oradagi uzilishda kalit abadiy qolib, foydalanuvchi bloklanmasin
        async with self.redis.pipeline(transaction=True) as pipe:
            count, _ = await pipe.incr(key).expire(key, ttl, nx=True).execute()
        return count

    async def __call__(self, handler, event: Update, data):
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)
        if user.id in settings.superusers or await self.redis.exists(ADMIN_CACHE_KEY.format(user.id)):
            return await handler(event, data)

        if await self._hit(f"thr:{user.id}", 1) > self.limit:
            # Takroriy buzuvchi: 1 daqiqada SPAM_VIOLATIONS martadan ko'p — muddatli avtomatik ban
            if await self._hit(f"thrv:{user.id}", 60) == SPAM_VIOLATIONS:
                if await auto_ban(user.id, SPAM_BAN_MINUTES, "Spam (avtomatik)"):
                    log.warning("Foydalanuvchi %s spam uchun %s daqiqaga banlandi", user.id, SPAM_BAN_MINUTES)
            if event.callback_query:
                await event.callback_query.answer()
            return None
        return await handler(event, data)
