"""Eslatmalar: to'lovga undash, VIP tugashi, adminlarga kutilayotgan chek.

Har daqiqada `tick` ishlaydi. Holat bazada/Redisda saqlanadi, shuning uchun bot qayta ishga tushsa
eslatmalar yo'qolmaydi va takrorlanmaydi.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import (
    InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, ReplyParameters,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import AdClick, AdView, Payment, PaymentReminder, Plan, User, ViewLog
from app.db.session import session_factory
from app.locales import t
from app.redis_client import get_redis
from app.services import ads, promos
from app.services.bans import get_active_ban
from app.services.review import review_targets
from app.services.settings_store import get_setting
from app.services.vip import money, plan_name
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

log = logging.getLogger("kinobot.reminders")

DEFAULT_PAY_SCHEDULE = "15,120,1440"   # daqiqalarda: 15 daqiqa, 2 soat, 24 soat
DEFAULT_PAY_EXPIRE_HOURS = 48
ADMIN_REMIND_AFTER_MIN = (30, 120)
SEND_PAUSE = 0.05                      # ~20 xabar/s
VIP_NOTICE_TTL = 60 * 86400


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _can_notify(session: AsyncSession, user: User | None) -> bool:
    if user is None or user.is_blocked:
        return False
    return await get_active_ban(session, user.id) is None


async def _send(bot: Bot, user: User, text: str, markup: Markup | None = None) -> bool:
    try:
        await bot.send_message(user.id, text, reply_markup=markup)
        return True
    except TelegramForbiddenError:
        user.is_blocked = True  # bot bloklangan — boshqa yubormaymiz
    except TelegramAPIError as e:
        log.warning("Eslatma yuborilmadi (%s): %s", user.id, e)
    return False


# ---------------------------------------------------------------- 1) to'lovga undash

async def _pay_schedule(session: AsyncSession) -> list[int]:
    raw = await get_setting(session, "remind_pay_minutes", DEFAULT_PAY_SCHEDULE)
    minutes = sorted({int(x) for x in raw.replace(" ", "").split(",") if x.isdigit() and int(x) > 0})
    return minutes or [int(x) for x in DEFAULT_PAY_SCHEDULE.split(",")]


async def process_payment_reminders(bot: Bot, now: datetime | None = None) -> int:
    """Tarif tanlab chek yubormaganlarga eslatma. Qaytaradi: yuborilgan xabarlar soni."""
    now = now or utcnow()
    sent = 0
    async with session_factory() as session:
        schedule = await _pay_schedule(session)
        expire_hours = int(await get_setting(session, "pay_expire_hours", str(DEFAULT_PAY_EXPIRE_HOURS)) or DEFAULT_PAY_EXPIRE_HOURS)

        # Juda eskirgan, chek yuborilmagan to'lovlar yopiladi (promo limiti qaytariladi)
        stale = (
            await session.scalars(
                select(Payment).where(
                    Payment.status == "created", Payment.created_at < now - timedelta(hours=expire_hours)
                )
            )
        ).all()
        for old in stale:
            old.status = "expired"
            await promos.release(session, old)
        await session.flush()

        payments = (
            await session.scalars(
                select(Payment).where(
                    Payment.status == "created", Payment.created_at <= now - timedelta(minutes=schedule[0])
                )
            )
        ).all()
        for payment in payments:
            done = set((await session.scalars(select(PaymentReminder.step).where(PaymentReminder.payment_id == payment.id))).all())
            age_min = (now - payment.created_at).total_seconds() / 60
            due = [i + 1 for i, m in enumerate(schedule) if age_min >= m and (i + 1) not in done]
            if not due:
                continue
            for step in due:  # o'tib ketgan bosqichlar ham belgilanadi (bot o'chiq turgan bo'lsa)
                session.add(PaymentReminder(payment_id=payment.id, step=step))
            await session.flush()

            user = await session.get(User, payment.user_id)
            if user.is_lifetime or not user.notify_reminders or not await _can_notify(session, user):
                continue
            plan = await session.get(Plan, payment.plan_id)
            lang = user.lang or "uz"
            step = min(due[-1], 3)
            text = t(lang, f"pay_remind_{step}", plan=esc(plan_name(plan, lang)), amount=money(payment.amount), id=payment.id)
            kb = Markup(
                inline_keyboard=[
                    [Btn(text=t(lang, "btn_continue_pay"), callback_data=f"pcont:{payment.id}")],
                    [Btn(text=t(lang, "btn_cancel_pay"), callback_data=f"pc:{payment.id}")],
                ]
            )
            if await _send(bot, user, text, kb):
                sent += 1
            await asyncio.sleep(SEND_PAUSE)
        await session.commit()
    return sent


# ---------------------------------------------------------------- 2) VIP tugashi

def vip_notice_kind(remaining: timedelta) -> str | None:
    if remaining > timedelta(days=3):
        return None
    if remaining > timedelta(days=1):
        return "3d"
    if remaining > timedelta(0):
        return "1d"
    if remaining > timedelta(days=-2):
        return "expired"
    if remaining > timedelta(days=-4):
        return "offer"
    return None


NOTICE_TEXT = {"3d": "vip_expiring_3d", "1d": "vip_expiring_1d", "expired": "vip_expired", "offer": "vip_expired_offer"}


async def process_vip_reminders(bot: Bot, now: datetime | None = None) -> int:
    """VIP tugashiga 3 kun, 1 kun, tugagan kuni va 2 kundan keyin xabar."""
    now = now or utcnow()
    redis = get_redis()
    sent = 0
    async with session_factory() as session:
        users = (
            await session.scalars(
                select(User).where(
                    User.is_lifetime.is_(False),
                    User.is_blocked.is_(False),
                    User.notify_reminders.is_(True),   # foydalanuvchi eslatmalarni o'chirmagan
                    User.vip_until.is_not(None),
                    User.vip_until > now - timedelta(days=4),
                    User.vip_until <= now + timedelta(days=3),
                )
            )
        ).all()
        for user in users:
            kind = vip_notice_kind(user.vip_until - now)
            if kind is None or not await _can_notify(session, user):
                continue
            busy = await session.scalar(
                select(Payment.id).where(Payment.user_id == user.id, Payment.status.in_(("created", "waiting_review"))).limit(1)
            )
            if busy:  # to'lov jarayonida bezovta qilmaymiz
                continue
            key = f"vipn:{user.id}:{kind}:{int(user.vip_until.timestamp())}"
            if not await redis.set(key, "1", ex=VIP_NOTICE_TTL, nx=True):
                continue  # bu muddat uchun allaqachon yuborilgan
            lang = user.lang or "uz"
            text = t(lang, NOTICE_TEXT[kind], until=fmt_dt(user.vip_until))
            kb = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_renew_vip"), callback_data="vip:plans")]])
            if await _send(bot, user, text, kb):
                sent += 1
            await asyncio.sleep(SEND_PAUSE)
        await session.commit()
    return sent


# ---------------------------------------------------------------- 3) adminlarga

async def process_admin_reminders(bot: Bot, now: datetime | None = None) -> int:
    """Chek 30 daqiqa va 2 soat tekshirilmasa — adminlarga eslatma (har biri bir martadan)."""
    now = now or utcnow()
    redis = get_redis()
    sent = 0
    async with session_factory() as session:
        payments = (
            await session.scalars(
                select(Payment).where(
                    Payment.status == "waiting_review",
                    Payment.submitted_at.is_not(None),
                    Payment.submitted_at <= now - timedelta(minutes=ADMIN_REMIND_AFTER_MIN[0]),
                )
            )
        ).all()
        for payment in payments:
            age_min = int((now - payment.submitted_at).total_seconds() / 60)
            step = 2 if age_min >= ADMIN_REMIND_AFTER_MIN[1] else 1
            if not await redis.set(f"admrem:{payment.id}:{step}", "1", ex=7 * 86400, nx=True):
                continue
            text = (
                f"⏰ <b>To'lov #{payment.id}</b> {age_min} daqiqadan beri tekshirilmayapti!\n"
                f"💰 {money(payment.amount)} so'm • 👤 <code>{payment.user_id}</code>"
            )
            kb = Markup(inline_keyboard=[[Btn(text="👁 Chekni ko'rish", callback_data=f"pv:{payment.id}")]])
            for chat_id in await review_targets(session):
                reply = None
                if payment.review_chat_id == chat_id and payment.review_message_id:
                    reply = ReplyParameters(message_id=payment.review_message_id, allow_sending_without_reply=True)
                try:
                    await bot.send_message(chat_id, text, reply_markup=kb, reply_parameters=reply)
                    sent += 1
                except TelegramAPIError as e:
                    log.warning("Admin eslatmasi yuborilmadi (%s): %s", chat_id, e)
    return sent


# ---------------------------------------------------------------- aylanish

DEFAULT_LOG_RETENTION_DAYS = 180
CLEANUP_BATCH = 20000


async def cleanup_old_logs(bot: Bot, force: bool = False) -> dict[str, int]:
    """Kuniga bir marta: eski batafsil yozuvlarni (kino ko'rishlar, reklama ko'rsatish/bosishlar) o'chiradi.

    Kinoning umumiy ko'rishlar soni (movies.views) va reklama hisoblagichi (ads.views) saqlanadi —
    faqat davr bo'yicha statistika uchun ishlatiladigan batafsil qatorlar o'chadi. Muddat: «🛠 Bot sozlamalari».
    """
    today = datetime.now(settings.tz).strftime("%Y%m%d")
    if not force and not await get_redis().set(f"cleanup:{today}", "1", ex=2 * 86400, nx=True):
        return {}
    async with session_factory() as session:
        raw = await get_setting(session, "log_retention_days", str(DEFAULT_LOG_RETENTION_DAYS))
        days = int(raw) if raw.isdigit() else DEFAULT_LOG_RETENTION_DAYS
        cutoff = utcnow() - timedelta(days=days)
        removed: dict[str, int] = {}
        for model in (ViewLog, AdView, AdClick):
            total = 0
            while True:  # bo'laklab: katta jadvalda uzoq qulf bo'lmasin
                batch = select(model.id).where(model.created_at < cutoff).limit(CLEANUP_BATCH).scalar_subquery()
                result = await session.execute(delete(model).where(model.id.in_(batch)))
                await session.commit()
                total += result.rowcount or 0
                if (result.rowcount or 0) < CLEANUP_BATCH:
                    break
            removed[model.__tablename__] = total
    if any(removed.values()):
        log.info("Eski loglar tozalandi (%s kundan eski): %s", days, removed)
    return removed


async def finish_ads(bot: Bot) -> int:
    async with session_factory() as session:
        n = await ads.finish_expired(session)
        await session.commit()
    return n


async def tick(bot: Bot) -> None:
    for job in (process_payment_reminders, process_vip_reminders, process_admin_reminders, finish_ads, cleanup_old_logs):
        try:
            await job(bot)
        except Exception:  # noqa: BLE001 — bitta ish xatosi boshqalarni to'xtatmasin
            log.exception("Eslatma ishi xatosi: %s", job.__name__)


async def run_forever(bot: Bot, interval: int = 60) -> None:
    log.info("Eslatmalar rejalashtiruvchisi ishga tushdi (har %s soniyada)", interval)
    while True:
        await asyncio.sleep(interval)
        await tick(bot)
