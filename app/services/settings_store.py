from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Setting


async def get_setting(session: AsyncSession, key: str, default: str = "") -> str:
    row = await session.get(Setting, key)
    return row.value if row else default


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(Setting, key)
    if row:
        row.value = value
    else:
        session.add(Setting(key=key, value=value))
    await session.flush()


async def reset_setting(session: AsyncSession, key: str) -> None:
    """Sozlamani standart qiymatga qaytaradi (yozuvni o'chiradi)."""
    await session.execute(delete(Setting).where(Setting.key == key))


async def get_contact(session: AsyncSession) -> str:
    """Aloqa uchun @username/havola (admin paneldan o'zgartiriladi, bo'lmasa .env dan)."""
    return await get_setting(session, "support_contact", settings.support_contact)
