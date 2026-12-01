from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Payment, Plan, PromoCode, User
from app.filters import text_is
from app.locales import t
from app.services import payments as pay
from app.services import promos
from app.services.review import review_targets, send_for_review
from app.services.settings_store import get_contact
from app.services.vip import active_cards, active_plans, money, plan_name
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

router = Router(name="user_vip")


# ---------------------------------------------------------------- tariflar

async def show_plans(bot: Bot, session: AsyncSession, user: User, lang: str, chat_id: int) -> None:
    pending = await pay.get_pending_review(session, user.id)
    if pending:
        await bot.send_message(chat_id, t(lang, "payment_pending", id=pending.id))
        return
    if user.is_lifetime:
        await bot.send_message(chat_id, t(lang, "vip_status_lifetime"))
        return

    if user.is_vip:
        status = t(lang, "vip_status_until", until=fmt_dt(user.vip_until))
    else:
        status = t(lang, "vip_status_none")

    promo = await promos.get_attached(session, user.id)
    if promo:
        status += "\n" + t(lang, "promo_attached", code=promo.code, desc=promos.describe(promo, lang, money))

    rows = []
    for p in await active_plans(session):
        discount = promos.discount_for(promo, p) if promo else 0
        key = "plan_button_promo" if discount else "plan_button"
        text = t(lang, key, emoji=p.emoji, name=plan_name(p, lang), price=money(p.price - discount))
        rows.append([Btn(text=text, callback_data=f"pl:{p.id}")])
    rows.append([Btn(text=t(lang, "btn_promo_enter"), callback_data="promo:enter")])
    await bot.send_message(chat_id, t(lang, "vip_intro", status=status), reply_markup=Markup(inline_keyboard=rows))


@router.message(text_is("btn_vip"))
async def vip_button(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    await show_plans(message.bot, session, user, lang, message.chat.id)


@router.callback_query(F.data == "vip:plans")
async def vip_plans_cb(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await call.answer()
    await show_plans(call.bot, session, user, lang, call.message.chat.id)


# ---------------------------------------------------------------- to'lov yaratish

@router.callback_query(F.data.startswith("pl:"))
async def choose_plan(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    pending = await pay.get_pending_review(session, user.id)
    if pending:
        await call.answer()
        return await call.message.answer(t(lang, "payment_pending", id=pending.id))
    plan = await session.get(Plan, int(call.data.split(":")[1]))
    if not plan or not plan.is_active:
        return await call.answer(t(lang, "plan_unavailable"), show_alert=True)
    if not await active_cards(session):
        await call.answer()
        return await call.message.answer(t(lang, "no_cards", contact=await get_contact(session)))

    promo = await promos.get_attached(session, user.id)
    wanted_discount = promos.discount_for(promo, plan) if promo else 0
    payment, applied = await pay.create_payment(session, user.id, plan, promo)
    if wanted_discount:  # promo shu tarifga mo'ljallangan edi: ishlatildi yoki endi mavjud emas
        await promos.detach(user.id)
    await call.answer()
    if wanted_discount and not applied:
        await call.message.answer(t(lang, "promo_gone"))
    await send_instructions(call.bot, session, lang, call.message.chat.id, payment, plan)


async def send_instructions(
    bot: Bot, session: AsyncSession, lang: str, chat_id: int, payment: Payment, plan: Plan
) -> None:
    """Karta ma'lumotlari va to'lov ko'rsatmasini yuboradi."""
    cards = await active_cards(session)
    cards_text = "\n\n".join(
        t(lang, "pay_card", bank=esc(c.bank_name), number=esc(c.number), holder=esc(c.holder)) for c in cards
    )
    promo_line = ""
    if payment.promo_id:
        promo = await session.get(PromoCode, payment.promo_id)
        promo_line = t(
            lang, "pay_promo_line", code=promo.code, discount=money(payment.original_amount - payment.amount),
            original=money(payment.original_amount),
        )
    kb = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_cancel_pay"), callback_data=f"pc:{payment.id}")]])
    await bot.send_message(
        chat_id,
        t(
            lang, "pay_instructions", plan=esc(plan_name(plan, lang)), amount=money(payment.amount), id=payment.id,
            cards=cards_text, promo_line=promo_line,
        ),
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("pcont:"))
async def continue_payment(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    """Eslatmadagi «To'lovni davom ettirish» tugmasi: ko'rsatmani qayta yuboradi."""
    payment = await session.get(Payment, int(call.data.split(":")[1]))
    await call.answer()
    if not payment or payment.user_id != user.id or payment.status != "created":
        retry = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_retry"), callback_data="vip:plans")]])
        return await call.message.answer(t(lang, "pay_gone"), reply_markup=retry)
    if not await active_cards(session):
        return await call.message.answer(t(lang, "no_cards", contact=await get_contact(session)))
    plan = await session.get(Plan, payment.plan_id)
    await send_instructions(call.bot, session, lang, call.message.chat.id, payment, plan)


@router.callback_query(F.data.startswith("pc:"))
async def cancel_payment(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    ok = await pay.cancel_payment(session, int(call.data.split(":")[1]), user.id)
    await call.answer()
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass
    if ok:
        retry = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_retry"), callback_data="vip:plans")]])
        await call.message.answer(t(lang, "pay_cancelled"), reply_markup=retry)


# ---------------------------------------------------------------- chek qabul qilish

class HasOpenPayment(BaseFilter):
    """Foydalanuvchida chek kutilayotgan to'lov bo'lsa True va `payment` ni handlerga beradi."""

    async def __call__(self, message: Message, session: AsyncSession, user: User) -> bool | dict:
        payment = await pay.get_open_payment(session, user.id)
        return {"payment": payment} if payment else False


@router.message(HasOpenPayment(), F.photo | F.document)
async def receive_receipt(
    message: Message, session: AsyncSession, user: User, lang: str, payment: Payment
) -> None:
    if message.photo:
        file_id, kind = message.photo[-1].file_id, "photo"
    else:
        doc = message.document
        if not (doc.mime_type and (doc.mime_type.startswith("image/") or doc.mime_type == "application/pdf")):
            return await message.answer(t(lang, "receipt_wrong"))
        file_id, kind = doc.file_id, "document"

    plan = await session.get(Plan, payment.plan_id)
    await pay.submit_receipt(session, payment, file_id, kind)
    targets = await review_targets(session)
    delivered = await send_for_review(message.bot, payment, user, plan, targets)
    await message.answer(t(lang, "receipt_received"))
    if not delivered:
        for admin_id in settings.superusers:
            try:
                await message.bot.send_message(
                    admin_id,
                    f"⚠️ To'lov #{payment.id} chekini adminlarga yuborib bo'lmadi "
                    f"(qayerga: {targets}). Bot cheklar guruhida bormi? "
                    "«🧾 To'lovlar → Kutilayotgan» orqali ko'ring.",
                )
            except TelegramAPIError:
                pass


# ---------------------------------------------------------------- ruxsatsizlar uchun

@router.callback_query(F.data.regexp(r"^(pa|pr|prr|pb):"))
async def no_permission(call: CallbackQuery, lang: str) -> None:
    """Chek tugmalarini ruxsatsiz odam bossa (admin handlerlari o'tkazib yuborgan)."""
    await call.answer(t(lang, "no_permission"), show_alert=True)
