from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Ban, User
from app.db.session import session_factory
from app.services.roles import is_admin


def _active_clause(now: datetime):
    return (Ban.is_active.is_(True), or_(Ban.expires_at.is_(None), Ban.expires_at > now))


async def get_active_ban(session: AsyncSession, user_id: int) -> Ban | None:
    """Faol banni qaytaradi. Muddati tugagan bo'lsa avtomatik ochadi."""
    now = datetime.now(timezone.utc)
    bans = (await session.scalars(select(Ban).where(Ban.user_id == user_id, Ban.is_active.is_(True)))).all()
    active: Ban | None = None
    for ban in bans:
        if ban.expires_at and ban.expires_at <= now:
            ban.is_active = False
        else:
            active = ban
    return active


async def ban_user(
    session: AsyncSession, user_id: int, admin_id: int | None, reason: str | None, duration: timedelta | None
) -> Ban:
    """Foydalanuvchini banlaydi (eski faol banlar yopiladi). duration=None — doimiy."""
    await session.execute(update(Ban).where(Ban.user_id == user_id, Ban.is_active.is_(True)).values(is_active=False))
    ban = Ban(
        user_id=user_id, reason=reason, banned_by=admin_id,
        expires_at=datetime.now(timezone.utc) + duration if duration else None,
    )
    session.add(ban)
    await session.flush()
    return ban


async def unban_user(session: AsyncSession, user_id: int) -> int:
    res = await session.execute(
        update(Ban).where(Ban.user_id == user_id, Ban.is_active.is_(True)).values(is_active=False).returning(Ban.id)
    )
    return len(res.all())


async def list_active(session: AsyncSession, offset: int = 0, limit: int = 10) -> tuple[list[Ban], int]:
    now = datetime.now(timezone.utc)
    clause = _active_clause(now)
    total = await session.scalar(select(func.count(Ban.id)).where(*clause)) or 0
    rows = (await session.scalars(select(Ban).where(*clause).order_by(Ban.id.desc()).offset(offset).limit(limit))).all()
    return list(rows), total


async def auto_ban(user_id: int, minutes: int, reason: str) -> bool:
    """Spam uchun avtomatik muddatli ban (adminlarga qo'llanmaydi)."""
    async with session_factory() as session:
        if await is_admin(session, user_id):
            return False
        if await session.get(User, user_id) is None:
            return False
        if await get_active_ban(session, user_id) is not None:
            return False
        await ban_user(session, user_id, None, reason, timedelta(minutes=minutes))
        await session.commit()
    return True
