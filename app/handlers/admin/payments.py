"""Admin: to'lov cheklarini tasdiqlash/rad etish (guruhda yoki shaxsiy chatda) va to'lovlar tarixi."""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Payment, Plan, User
from app.filters import HasPerm, text_is
from app.locales import t
from app.services import payments as pay
from app.services import vip
from app.services.audit import log_action
from app.services.review import admin_label, finalize_review, reasons_kb, review_kb, send_for_review
from app.services.settings_store import get_contact
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

log = logging.getLogger("kinobot.payments")
router = Router(name="admin_payments")
router.message.filter(HasPerm("payments"))
router.callback_query.filter(HasPerm("payments"))

STATUS_LABEL = {
    "created": "🕓 chek kutilmoqda", "waiting_review": "⏳ tekshiruvda", "approved": "✅ tasdiqlangan",
    "rejected": "❌ rad etilgan", "cancelled": "🚫 bekor", "expired": "⌛ muddati o'tgan",
}


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "pm_pending")), KeyboardButton(text=t("uz", "pm_history"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


@router.message(text_is("adm_payments"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("🧾 <b>To'lovlar</b>", reply_markup=section_kb())
    await show_pending(message, session)


# ---------------------------------------------------------------- ro'yxatlar

@router.message(text_is("pm_pending"))
async def pending_cmd(message: Message, session: AsyncSession) -> None:
    await show_pending(message, session)


async def show_pending(message: Message, session: AsyncSession) -> None:
    rows = list(
        (await session.scalars(select(Payment).where(Payment.status == "waiting_review").order_by(Payment.id))).all()
    )
    if not rows:
        return await message.answer("✅ Kutilayotgan to'lovlar yo'q.")
    buttons = [
        [Btn(text=f"#{p.id} • {vip.money(p.amount)} so'm • {fmt_dt(p.submitted_at)}", callback_data=f"pv:{p.id}")]
        for p in rows[:30]
    ]
    await message.answer(
        f"⏳ <b>Kutilayotgan to'lovlar: {len(rows)}</b>\nKo'rish uchun tanlang 👇", reply_markup=Markup(inline_keyboard=buttons)
    )


@router.callback_query(F.data.startswith("pv:"))
async def view_payment(call: CallbackQuery, session: AsyncSession) -> None:
    """Chekni shu chatga qayta yuboradi (guruhda o'tkazib yuborilgan bo'lsa)."""
    payment = await session.get(Payment, int(call.data.split(":")[1]))
    await call.answer()
    if not payment or payment.status != "waiting_review":
        return await call.message.answer("ℹ️ Bu to'lov allaqachon ko'rib chiqilgan.")
    user = await session.get(User, payment.user_id)
    plan = await session.get(Plan, payment.plan_id)
    await send_for_review(call.bot, payment, user, plan, targets=[call.message.chat.id])


@router.message(text_is("pm_history"))
async def history(message: Message, session: AsyncSession) -> None:
    rows = list((await session.scalars(select(Payment).order_by(Payment.id.desc()).limit(25))).all())
    if not rows:
        return await message.answer("📭 To'lovlar hali yo'q.")
    lines = ["📜 <b>Oxirgi to'lovlar:</b>\n"]
    for p in rows:
        lines.append(
            f"#{p.id} • <code>{p.user_id}</code> • {vip.money(p.amount)} so'm • {STATUS_LABEL.get(p.status, p.status)}"
        )
    await message.answer("\n".join(lines))


# ---------------------------------------------------------------- qaror

async def _load(session: AsyncSession, payment: Payment) -> tuple[User, Plan]:
    return await session.get(User, payment.user_id), await session.get(Plan, payment.plan_id)


async def _already_handled(call: CallbackQuery, session: AsyncSession, payment_id: int) -> None:
    await call.answer("ℹ️ Bu to'lov allaqachon ko'rib chiqilgan.", show_alert=True)
    payment = await session.get(Payment, payment_id)
    if payment and payment.status != "waiting_review":
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError:
            pass


@router.callback_query(F.data.startswith("pa:"))
async def approve(call: CallbackQuery, session: AsyncSession) -> None:
    payment_id = int(call.data.split(":")[1])
    payment = await pay.decide(session, payment_id, call.from_user.id, "approved")
    if payment is None:
        return await _already_handled(call, session, payment_id)

    user, plan = await _load(session, payment)
    until = vip.grant_plan(user, plan)
    await log_action(session, call.from_user.id, "payment.approve", "payment", payment.id, {"user": user.id, "plan": plan.id})
    await session.flush()

    lang = user.lang or "uz"
    until_text = fmt_dt(until) if until else t(lang, "until_lifetime")
    try:
        await call.bot.send_message(
            user.id, t(lang, "vip_granted", plan=esc(vip.plan_name(plan, lang)), until=until_text)
        )
    except TelegramAPIError as e:
        log.warning("Foydalanuvchiga VIP xabari yuborilmadi (%s): %s", user.id, e)

    status = f"✅ <b>Tasdiqlandi</b> — {admin_label(call.from_user)}, {fmt_dt(payment.reviewed_at)}"
    await finalize_review(call.bot, payment, user, plan, status)
    await call.answer("✅ Tasdiqlandi")


@router.callback_query(F.data.startswith("pr:"))
async def reject_menu(call: CallbackQuery) -> None:
    payment_id = int(call.data.split(":")[1])
    await call.message.edit_reply_markup(reply_markup=reasons_kb(payment_id))
    await call.answer("Rad etish sababini tanlang")


@router.callback_query(F.data.startswith("pb:"))
async def reject_back(call: CallbackQuery) -> None:
    await call.message.edit_reply_markup(reply_markup=review_kb(int(call.data.split(":")[1])))
    await call.answer()


@router.callback_query(F.data.startswith("prr:"))
async def reject(call: CallbackQuery, session: AsyncSession) -> None:
    _, payment_id_str, key = call.data.split(":")
    payment_id = int(payment_id_str)
    payment = await pay.decide(session, payment_id, call.from_user.id, "rejected", reason=pay.REJECT_REASONS[key])
    if payment is None:
        return await _already_handled(call, session, payment_id)

    user, plan = await _load(session, payment)
    await log_action(session, call.from_user.id, "payment.reject", "payment", payment.id, {"reason": key})
    lang = user.lang or "uz"
    retry = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_retry"), callback_data="vip:plans")]])
    try:
        await call.bot.send_message(
            user.id,
            t(lang, "payment_rejected", id=payment.id, reason=t(lang, f"reason_{key}"), contact=await get_contact(session)),
            reply_markup=retry,
        )
    except TelegramAPIError as e:
        log.warning("Foydalanuvchiga rad xabari yuborilmadi (%s): %s", user.id, e)

    status = (
        f"❌ <b>Rad etildi</b> — {admin_label(call.from_user)}, {fmt_dt(payment.reviewed_at)}\n"
        f"📝 {pay.REJECT_REASONS[key]}"
    )
    await finalize_review(call.bot, payment, user, plan, status)
    await call.answer("❌ Rad etildi")
