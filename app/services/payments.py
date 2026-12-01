from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment, Plan, PromoCode
from app.services import promos

REJECT_REASONS = {
    "1": "Chek noto'g'ri",
    "2": "Summa mos emas",
    "3": "To'lov tushmadi",
    "4": "Boshqa sabab",
}


async def create_payment(
    session: AsyncSession, user_id: int, plan: Plan, promo: PromoCode | None = None
) -> tuple[Payment, bool]:
    """Yangi to'lov. Eski tugallanmagan to'lovlar bekor qilinadi (promo limiti qaytariladi).

    Qaytaradi: (to'lov, promo_qo'llandimi). Promo limiti shu paytda tugagan bo'lsa, to'lov asl narxda yaratiladi.
    """
    old = (await session.scalars(select(Payment).where(Payment.user_id == user_id, Payment.status == "created"))).all()
    for p in old:
        p.status = "cancelled"
        await promos.release(session, p)

    discount = promos.discount_for(promo, plan) if promo else 0
    payment = Payment(
        user_id=user_id, plan_id=plan.id, original_amount=plan.price, amount=plan.price - discount,
        promo_id=promo.id if (promo and discount) else None,
    )
    session.add(payment)
    await session.flush()

    applied = bool(payment.promo_id)
    if applied and not await promos.reserve(session, promo.id, user_id, payment.id):
        payment.promo_id, payment.amount, applied = None, plan.price, False
        await session.flush()
    return payment, applied


async def get_open_payment(session: AsyncSession, user_id: int) -> Payment | None:
    """Chek kutilayotgan (created) oxirgi to'lov."""
    return await session.scalar(
        select(Payment).where(Payment.user_id == user_id, Payment.status == "created").order_by(Payment.id.desc())
    )


async def get_pending_review(session: AsyncSession, user_id: int) -> Payment | None:
    return await session.scalar(
        select(Payment)
        .where(Payment.user_id == user_id, Payment.status == "waiting_review")
        .order_by(Payment.id.desc())
    )


async def cancel_payment(session: AsyncSession, payment_id: int, user_id: int) -> bool:
    res = await session.execute(
        update(Payment)
        .where(Payment.id == payment_id, Payment.user_id == user_id, Payment.status == "created")
        .values(status="cancelled")
        .returning(Payment.id)
    )
    if res.scalar_one_or_none() is None:
        return False
    payment = await session.get(Payment, payment_id, populate_existing=True)
    await promos.release(session, payment)
    return True


async def submit_receipt(session: AsyncSession, payment: Payment, file_id: str, kind: str) -> None:
    payment.receipt_file_id = file_id
    payment.receipt_type = kind
    payment.status = "waiting_review"
    payment.submitted_at = datetime.now(timezone.utc)  # func.now() emas: qiymat darhol o'qiladi
    await session.flush()


async def decide(
    session: AsyncSession, payment_id: int, admin_id: int, status: str, reason: str | None = None
) -> Payment | None:
    """Atomik qaror: faqat 'waiting_review' holatidagi to'lovga bir marta qo'llanadi.

    Ikki admin bir vaqtda bossa, bittasigina o'tadi (ikkinchisiga None qaytadi).
    Rad etilsa promo limiti qaytariladi.
    """
    res = await session.execute(
        update(Payment)
        .where(Payment.id == payment_id, Payment.status == "waiting_review")
        .values(status=status, reviewed_by=admin_id, reviewed_at=func.now(), reject_reason=reason)
        .returning(Payment.id)
    )
    if res.scalar_one_or_none() is None:
        return None
    payment = await session.get(Payment, payment_id, populate_existing=True)
    if status == "rejected":
        await promos.release(session, payment)
    return payment
