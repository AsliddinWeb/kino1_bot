import asyncio

from aiogram import BaseMiddleware
from aiogram.types import Update


class PerUserSerialMiddleware(BaseMiddleware):
    """Bitta foydalanuvchining update'larini navbat bilan (ketma-ket) ishlaydi.

    Webhook/polling update'larni parallel ishlaydi. Admin albom qilib 10 ta videoni birdan yuborsa,
    ular bir vaqtda ishlanib, qism raqamlari to'qnashadi; yangi foydalanuvchining birinchi ikki xabari
    bir vaqtda kelsa, bazaga ikki marta yozishga urinadi. Har foydalanuvchiga alohida qulf shuni oldini oladi
    (turli foydalanuvchilar baribir parallel ishlanadi). Bitta jarayon uchun yetarli (bizda bitta bot konteyneri).
    """

    def __init__(self) -> None:
        self._locks: dict[int, asyncio.Lock] = {}
        self._users: dict[int, int] = {}

    async def __call__(self, handler, event: Update, data):
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)
        uid = user.id
        lock = self._locks.setdefault(uid, asyncio.Lock())
        self._users[uid] = self._users.get(uid, 0) + 1
        try:
            async with lock:
                return await handler(event, data)
        finally:
            self._users[uid] -= 1
            if not self._users[uid]:  # xotira o'smasin: navbatda hech kim qolmasa qulfni o'chiramiz
                del self._users[uid]
                self._locks.pop(uid, None)
