import logging

from aiogram import BaseMiddleware
from aiogram.types import Update
from redis.asyncio import Redis

from app.services.bans import auto_ban

log = logging.getLogger("kinobot.throttle")
SPAM_VIOLATIONS = 40   # 1 daqiqada shuncha marta limitdan oshsa — ban
SPAM_BAN_MINUTES = 60


class ThrottlingMiddleware(BaseMiddleware):
    """Bitta foydalanuvchidan soniyasiga ruxsat etilganidan ko'p so'rovni tashlab yuboradi."""

    def __init__(self, redis: Redis, limit: int):
        self.redis = redis
        self.limit = limit

    async def __call__(self, handler, event: Update, data):
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        key = f"thr:{user.id}"
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, 1)
        if count > self.limit:
            # Takroriy buzuvchi: 1 daqiqada SPAM_VIOLATIONS martadan ko'p — muddatli avtomatik ban
            violations = await self.redis.incr(f"thrv:{user.id}")
            if violations == 1:
                await self.redis.expire(f"thrv:{user.id}", 60)
            if violations == SPAM_VIOLATIONS:
                if await auto_ban(user.id, SPAM_BAN_MINUTES, "Spam (avtomatik)"):
                    log.warning("Foydalanuvchi %s spam uchun %s daqiqaga banlandi", user.id, SPAM_BAN_MINUTES)
            if event.callback_query:
                await event.callback_query.answer()
            return None
        return await handler(event, data)
