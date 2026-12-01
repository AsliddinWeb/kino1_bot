"""Majburiy kanallar: ro'yxat, a'zolikni tekshirish, ulanish xatolarini adminga bildirish."""
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import JoinRequest, RequiredChannel
from app.redis_client import get_redis
from app.utils.text import esc

log = logging.getLogger("kinobot.channels")

KIND_LABEL = {"public": "🌐 Ochiq", "private": "🔒 Yopiq", "join_request": "📝 Zayavkali"}
MEMBER_CACHE_SECONDS = 60
ERROR_NOTICE_SECONDS = 6 * 3600


async def active_channels(session: AsyncSession) -> list[RequiredChannel]:
    return list(
        (
            await session.scalars(
                select(RequiredChannel).where(RequiredChannel.is_active.is_(True)).order_by(RequiredChannel.sort, RequiredChannel.id)
            )
        ).all()
    )


async def _report_problem(bot: Bot, ch: RequiredChannel, error: Exception) -> None:
    """Kanalni tekshirib bo'lmasa superuserlarga (6 soatda 1 marta) xabar beradi."""
    if not await get_redis().set(f"chan_err:{ch.chat_id}", "1", ex=ERROR_NOTICE_SECONDS, nx=True):
        return
    text = (
        f"⚠️ <b>Majburiy kanalni tekshirib bo'lmadi</b>\n📢 {esc(ch.title)} (<code>{ch.chat_id}</code>)\n"
        f"Sabab: {esc(error)}\n\nBot kanalda admin ekanini tekshiring. Shu vaqtgacha bu kanal talab qilinmaydi."
    )
    for admin_id in settings.superusers:
        try:
            await bot.send_message(admin_id, text)
        except TelegramAPIError:
            pass


async def is_member(bot: Bot, session: AsyncSession, user_id: int, ch: RequiredChannel) -> bool | None:
    """True/False; kanalni tekshirib bo'lmasa None."""
    redis = get_redis()
    cache_key = f"sub:{user_id}:{ch.chat_id}"
    if await redis.get(cache_key):
        return True
    try:
        m = await bot.get_chat_member(ch.chat_id, user_id)
    except TelegramAPIError as e:
        log.warning("Kanal tekshirilmadi %s: %s", ch.chat_id, e)
        await _report_problem(bot, ch, e)
        return None

    joined = m.status in ("member", "administrator", "creator") or (
        m.status == "restricted" and getattr(m, "is_member", False)
    )
    if not joined and ch.kind == "join_request":
        joined = (
            await session.scalar(
                select(JoinRequest.id).where(JoinRequest.user_id == user_id, JoinRequest.chat_id == ch.chat_id)
            )
        ) is not None
    if joined:
        await redis.set(cache_key, "1", ex=MEMBER_CACHE_SECONDS)
    return joined


async def missing_channels(bot: Bot, session: AsyncSession, user_id: int) -> list[RequiredChannel]:
    """Foydalanuvchi hali obuna bo'lmagan kanallar (tekshirib bo'lmaydiganlari o'tkazib yuboriladi)."""
    missing = []
    for ch in await active_channels(session):
        if await is_member(bot, session, user_id, ch) is False:
            missing.append(ch)
    return missing
