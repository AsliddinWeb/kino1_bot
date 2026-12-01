from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Card, Plan, User


def money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def plan_name(plan: Plan, lang: str) -> str:
    return plan.name_ru if lang == "ru" else plan.name_uz


async def active_plans(session: AsyncSession) -> list[Plan]:
    return list((await session.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort, Plan.id))).all())


async def active_cards(session: AsyncSession) -> list[Card]:
    return list((await session.scalars(select(Card).where(Card.is_active.is_(True)).order_by(Card.sort, Card.id))).all())


def grant_days(user: User, days: int) -> datetime:
    """Faol VIP bo'lsa muddat ustiga qo'shiladi, bo'lmasa hozirdan boshlanadi."""
    now = datetime.now(timezone.utc)
    base = user.vip_until if user.vip_until and user.vip_until > now else now
    user.vip_until = base + timedelta(days=days)
    return user.vip_until


def grant_plan(user: User, plan: Plan) -> datetime | None:
    """Tarifni foydalanuvchiga beradi. Umrbod bo'lsa None qaytaradi."""
    if plan.is_lifetime:
        user.is_lifetime = True
        return None
    return grant_days(user, plan.days or 0)
