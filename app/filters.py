from aiogram import F
from aiogram.filters import BaseFilter
from aiogram.types import Message, TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession

from app.locales import all_langs
from app.services.roles import has_permission


def text_is(key: str):
    """Tugma matni (barcha tillarda) bo'yicha filtr."""
    return F.text.in_(all_langs(key))


class IsAdmin(BaseFilter):
    async def __call__(self, message: Message, is_admin: bool = False) -> bool:
        return is_admin


class IsSuperuser(BaseFilter):
    async def __call__(self, message: Message, is_superuser: bool = False) -> bool:
        return is_superuser


class HasPerm(BaseFilter):
    """Admin ruxsatini tekshiradi (Message va CallbackQuery uchun)."""

    def __init__(self, permission: str):
        self.permission = permission

    async def __call__(self, event: TelegramObject, session: AsyncSession, event_from_user=None) -> bool:
        if event_from_user is None:
            return False
        return await has_permission(session, event_from_user.id, self.permission)
