from aiogram import BaseMiddleware
from aiogram.types import Update
from sqlalchemy.ext.asyncio import async_sessionmaker


class DbSessionMiddleware(BaseMiddleware):
    """Har update uchun DB sessiya ochadi; handler xatosiz tugasa commit qiladi."""

    def __init__(self, factory: async_sessionmaker):
        self.factory = factory

    async def __call__(self, handler, event: Update, data):
        async with self.factory() as session:
            data["session"] = session
            try:
                result = await handler(event, data)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise
