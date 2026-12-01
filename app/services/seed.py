from sqlalchemy import func, select

from app.db.models import Plan
from app.db.session import session_factory

DEFAULT_PLANS = [
    # (nomi uz, nomi ru, emoji, kun, umrbod, narx)
    ("Kunlik", "Дневной", "⚡", 1, False, 3_000),
    ("Haftalik", "Недельный", "📅", 7, False, 15_000),
    ("Oylik", "Месячный", "🔥", 30, False, 39_000),
    ("Yillik", "Годовой", "🏆", 365, False, 299_000),
    ("Umrbod", "Навсегда", "👑", None, True, 499_000),
]


async def seed_defaults() -> None:
    """Birinchi ishga tushishda boshlang'ich tariflarni yaratadi (keyin admin paneldan o'zgartiriladi)."""
    async with session_factory() as session:
        if await session.scalar(select(func.count(Plan.id))):
            return
        for i, (uz, ru, emoji, days, lifetime, price) in enumerate(DEFAULT_PLANS):
            session.add(Plan(name_uz=uz, name_ru=ru, emoji=emoji, days=days, is_lifetime=lifetime, price=price, sort=i))
        await session.commit()
