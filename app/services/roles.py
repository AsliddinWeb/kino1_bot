from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Admin, AdminPermission


PERMISSIONS = {
    "movies": "🎬 Kinolar",
    "channels": "📢 Kanallar",
    "cards": "💳 Kartalar",
    "plans": "💎 Tariflar",
    "payments": "🧾 To'lovlar",
    "ads": "📣 Reklamalar",
    "promo": "🎟 Promo-kodlar",
    "referral": "🤝 Referal",
    "broadcast": "📨 Xabar yuborish",
    "users": "👤 Foydalanuvchilar",
    "ban": "🚫 Ban",
    "stats": "📊 Statistika",
    "settings": "🛠 Bot sozlamalari",
}


def is_superuser(user_id: int) -> bool:
    return user_id in settings.superusers


async def is_admin(session: AsyncSession, user_id: int) -> bool:
    """Superuser ham admin hisoblanadi."""
    if is_superuser(user_id):
        return True
    return await session.get(Admin, user_id) is not None


async def get_permissions(session: AsyncSession, user_id: int) -> set[str]:
    """Adminning barcha ruxsatlari. Superuserda hammasi bor."""
    if is_superuser(user_id):
        return set(PERMISSIONS)
    rows = await session.scalars(select(AdminPermission.permission).where(AdminPermission.admin_id == user_id))
    return set(rows.all())


async def has_permission(session: AsyncSession, user_id: int, permission: str) -> bool:
    """Superuser — hamma ruxsat. Oddiy admin — faqat unga berilgan ruxsatlar."""
    if is_superuser(user_id):
        return True
    if await session.get(Admin, user_id) is None:
        return False
    found = await session.scalar(
        select(AdminPermission.id).where(
            AdminPermission.admin_id == user_id, AdminPermission.permission == permission
        )
    )
    return found is not None
