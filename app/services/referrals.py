"""Referal tizimi: taklif qilingan foydalanuvchi obunadan o'tib, birinchi kinoga yetganda taklif qiluvchiga bonus."""
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Referral, User
from app.locales import t
from app.services.bans import get_active_ban
from app.services.settings_store import get_setting
from app.services.vip import grant_days
from app.utils.timefmt import fmt_dt

log = logging.getLogger("kinobot.referrals")


async def bonus_days(session: AsyncSession) -> int:
    """Har bir haqiqiy taklif uchun beriladigan VIP kunlar (0 = referal o'chiq)."""
    raw = await get_setting(session, "ref_bonus_days", str(settings.ref_bonus_days))
    return int(raw) if raw.isdigit() else settings.ref_bonus_days


async def qualify(session: AsyncSession, bot: Bot, user: User) -> int:
    """Taklif qilingan foydalanuvchi talabga javob berdi: bonus beradi. Berilgan kunlar sonini qaytaradi.

    Bir foydalanuvchi faqat bir marta hisoblanadi (referred_id unique + ON CONFLICT DO NOTHING).
    """
    if not user.referrer_id:
        return 0
    days = await bonus_days(session)
    if days <= 0:
        return 0
    referrer = await session.get(User, user.referrer_id)
    if referrer is None or referrer.id == user.id:
        return 0

    rid = (
        await session.execute(
            pg_insert(Referral)
            .values(referrer_id=referrer.id, referred_id=user.id, rewarded=False, bonus_days=0)
            .on_conflict_do_nothing(index_elements=["referred_id"])
            .returning(Referral.id)
        )
    ).scalar_one_or_none()
    if rid is None:
        return 0  # allaqachon hisoblangan

    if await get_active_ban(session, referrer.id) is not None or referrer.is_lifetime:
        # Banlangan taklif qiluvchiga bonus berilmaydi; umrbod VIP'ga kerak emas
        if referrer.is_lifetime:
            await session.execute(update(Referral).where(Referral.id == rid).values(rewarded=True))
        return 0

    until = grant_days(referrer, days)
    await session.execute(update(Referral).where(Referral.id == rid).values(rewarded=True, bonus_days=days))
    await session.flush()
    try:
        await bot.send_message(
            referrer.id, t(referrer.lang, "ref_reward", days=days, until=fmt_dt(until))
        )
    except TelegramAPIError as e:
        log.info("Referal xabari yuborilmadi (%s): %s", referrer.id, e)
    return days


async def user_stats(session: AsyncSession, user_id: int) -> tuple[int, int]:
    """(hisoblangan takliflar soni, olingan bonus kunlar)."""
    row = (
        await session.execute(
            select(func.count(Referral.id), func.coalesce(func.sum(Referral.bonus_days), 0)).where(
                Referral.referrer_id == user_id
            )
        )
    ).one()
    return int(row[0]), int(row[1])
