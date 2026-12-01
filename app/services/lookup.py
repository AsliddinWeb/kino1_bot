"""Admin uchun foydalanuvchini topish: ID, @username yoki forward qilingan xabar orqali."""
import re

from aiogram.types import Message, MessageOriginUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User


async def resolve_user(session: AsyncSession, message: Message, create_stub: bool = False) -> User | None:
    """Topilmasa None. create_stub=True bo'lsa, ID bo'yicha noma'lum foydalanuvchi uchun yozuv yaratadi
    (hali botga kirmaganlarni oldindan banlash / admin qilish uchun)."""
    origin = message.forward_origin
    if isinstance(origin, MessageOriginUser):
        return await _by_id(session, origin.sender_user.id, create_stub, origin.sender_user.full_name)

    text = (message.text or "").strip()
    if re.fullmatch(r"\d{4,15}", text):
        return await _by_id(session, int(text), create_stub, "")
    m = re.fullmatch(r"@?([A-Za-z][A-Za-z0-9_]{3,31})", text)
    if m:
        return await session.scalar(select(User).where(func.lower(User.username) == m.group(1).lower()))
    return None


async def _by_id(session: AsyncSession, user_id: int, create_stub: bool, name: str) -> User | None:
    user = await session.get(User, user_id)
    if user is None and create_stub:
        user = User(id=user_id, full_name=name)
        session.add(user)
        await session.flush()
    return user
