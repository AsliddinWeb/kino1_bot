"""Promo-kodlar: tekshirish, band qilish/qaytarish, chegirma hisoblash, bepul kunlarni berish."""
import re
import secrets
import string
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment, Plan, PromoCode, PromoUse, User
from app.locales import t
from app.redis_client import get_redis
from app.services.vip import active_plans, grant_days

MIN_PRICE = 1000  # chegirmadan keyin ham shundan arzon bo'lmaydi
ATTACH_TTL = 24 * 3600
CODE_RE = re.compile(r"^[A-Z0-9_-]{3,32}$")
KIND_LABEL = {"percent": "📉 Foiz", "amount": "💵 Summa", "free_days": "🎁 Bepul kunlar"}


def normalize(code: str) -> str:
    return code.strip().upper()


def generate_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(8))


def discount_for(promo: PromoCode, plan: Plan) -> int:
    """Tarifga qo'llanadigan chegirma (so'm). Foiz/summa turlari uchun; boshqasida 0."""
    if promo.kind not in ("percent", "amount"):
        return 0
    if promo.plan_ids and plan.id not in promo.plan_ids:
        return 0
    raw = plan.price * promo.value // 100 if promo.kind == "percent" else promo.value
    return max(0, min(raw, plan.price - MIN_PRICE))


async def check_code(session: AsyncSession, user_id: int, code: str) -> tuple[PromoCode | None, str | None]:
    """(promo, None) yoki (None, xato_kaliti). Xato kalitlari locale'dagi `promo_*` matnlari."""
    promo = await session.scalar(select(PromoCode).where(PromoCode.code == normalize(code)))
    if promo is None or not promo.is_active:
        return None, "promo_not_found"
    if promo.expires_at and promo.expires_at <= datetime.now(timezone.utc):
        return None, "promo_expired"
    if promo.max_uses is not None and promo.used_count >= promo.max_uses:
        return None, "promo_exhausted"
    if promo.per_user_once:
        used = await session.scalar(select(PromoUse.id).where(PromoUse.promo_id == promo.id, PromoUse.user_id == user_id))
        if used:
            return None, "promo_used"
    if promo.kind in ("percent", "amount"):
        plans = await active_plans(session)
        if not any(discount_for(promo, p) > 0 for p in plans):
            return None, "promo_not_applicable"
    return promo, None


async def _lock_user(session: AsyncSession, user_id: int) -> None:
    """Bir foydalanuvchining bir vaqtdagi amallarini ketma-ketlashtiradi (qo'sh ishlatishdan himoya)."""
    await session.execute(select(User.id).where(User.id == user_id).with_for_update())


async def reserve(session: AsyncSession, promo_id: int, user_id: int, payment_id: int | None = None) -> bool:
    """Limitni atomik band qiladi. Limit tugagan/muddati o'tgan bo'lsa False."""
    res = await session.execute(
        update(PromoCode)
        .where(
            PromoCode.id == promo_id,
            PromoCode.is_active.is_(True),
            or_(PromoCode.max_uses.is_(None), PromoCode.used_count < PromoCode.max_uses),
            or_(PromoCode.expires_at.is_(None), PromoCode.expires_at > func.now()),
        )
        .values(used_count=PromoCode.used_count + 1)
        .returning(PromoCode.id)
    )
    if res.scalar_one_or_none() is None:
        return False
    session.add(PromoUse(promo_id=promo_id, user_id=user_id, payment_id=payment_id))
    await session.flush()
    return True


async def release(session: AsyncSession, payment: Payment) -> None:
    """To'lov bekor/rad/eskirganda promo limitini qaytaradi."""
    if not payment.promo_id:
        return
    removed = await session.execute(delete(PromoUse).where(PromoUse.payment_id == payment.id).returning(PromoUse.id))
    if removed.first() is not None:
        await session.execute(
            update(PromoCode).where(PromoCode.id == payment.promo_id, PromoCode.used_count > 0).values(used_count=PromoCode.used_count - 1)
        )


async def redeem_free_days(session: AsyncSession, user: User, promo: PromoCode) -> datetime | None:
    """Bepul kunli promo-kod: darhol VIP beradi. Muvaffaqiyatsiz bo'lsa None."""
    await _lock_user(session, user.id)
    promo2, err = await check_code(session, user.id, promo.code)
    if err or promo2 is None or not await reserve(session, promo.id, user.id):
        return None
    return grant_days(user, promo.value)


# ---- foydalanuvchiga biriktirilgan (foiz/summa) promo

async def attach(user_id: int, promo_id: int) -> None:
    await get_redis().set(f"promo:{user_id}", str(promo_id), ex=ATTACH_TTL)


async def detach(user_id: int) -> None:
    await get_redis().delete(f"promo:{user_id}")


async def get_attached(session: AsyncSession, user_id: int) -> PromoCode | None:
    raw = await get_redis().get(f"promo:{user_id}")
    if not raw:
        return None
    promo = await session.get(PromoCode, int(raw))
    if promo is None:
        await detach(user_id)
        return None
    _, err = await check_code(session, user_id, promo.code)
    if err:
        await detach(user_id)
        return None
    return promo


def describe(promo: PromoCode, lang: str, money) -> str:
    if promo.kind == "percent":
        return t(lang, "promo_desc_percent", value=promo.value)
    if promo.kind == "amount":
        return t(lang, "promo_desc_amount", value=money(promo.value))
    return t(lang, "promo_desc_days", value=promo.value)
