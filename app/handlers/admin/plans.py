"""Admin: VIP tariflar (matnlar faqat o'zbekcha)."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment, Plan
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services.audit import log_action
from app.services.vip import money
from app.states.billing import AddPlan, EditPlan
from app.utils.text import esc

router = Router(name="admin_plans")
router.message.filter(HasPerm("plans"))
router.callback_query.filter(HasPerm("plans"))

FIELDS = {"price": "💰 Narx", "days": "📆 Kun soni", "name_uz": "✏️ Nom (uz)", "name_ru": "🇷🇺 Nom (ru)", "emoji": "😀 Emoji"}


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "pl_add")), KeyboardButton(text=t("uz", "pl_list"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="plcancel")]])


def describe(p: Plan) -> str:
    duration = "👑 umrbod" if p.is_lifetime else f"{p.days} kun"
    return f"{esc(p.emoji)} {esc(p.name_uz)} — {money(p.price)} so'm ({duration})"  # HTML matnlar uchun


@router.message(text_is("adm_plans"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("💎 <b>VIP tariflar</b>", reply_markup=section_kb())
    await show_list(message, session)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "plcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- ro'yxat va karta

@router.message(text_is("pl_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    plans = list((await session.scalars(select(Plan).order_by(Plan.sort, Plan.id))).all())
    if not plans:
        text, markup = "📭 Tariflar yo'q. <b>➕ Tarif qo'shish</b> tugmasini bosing.", None
    else:
        text = "📋 <b>Tariflar:</b>\n\n" + "\n".join(f"{'✅' if p.is_active else '⏸'} {describe(p)}" for p in plans)
        markup = Markup(inline_keyboard=[[Btn(text=f"{p.emoji} {p.name_uz}", callback_data=f"ap:{p.id}")] for p in plans])
    if edit:
        await target.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


async def show_plan(target: Message, session: AsyncSession, plan_id: int) -> None:
    p = await session.get(Plan, plan_id)
    if not p:
        return await target.edit_text("😕 Topilmadi.")
    rows = [
        [Btn(text=label, callback_data=f"ape:{p.id}:{f}") for f, label in list(FIELDS.items())[i : i + 2]]
        for i in range(0, len(FIELDS), 2)
    ]
    rows.append([Btn(text="⏸ To'xtatish" if p.is_active else "▶️ Yoqish", callback_data=f"apx:{p.id}")])
    rows.append([Btn(text="🗑 O'chirish", callback_data=f"apd:{p.id}"), Btn(text="🔙 Orqaga", callback_data="aplist")])
    await target.edit_text(
        f"{'✅' if p.is_active else '⏸'} <b>{describe(p)}</b>\nRus nomi: {esc(p.name_ru)}", reply_markup=Markup(inline_keyboard=rows)
    )


@router.callback_query(F.data == "aplist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, edit=True)
    await call.answer()


@router.callback_query(F.data.regexp(r"^ap:\d+$"))
async def open_plan(call: CallbackQuery, session: AsyncSession) -> None:
    await show_plan(call.message, session, int(call.data.split(":")[1]))
    await call.answer()


@router.callback_query(F.data.startswith("apx:"))
async def toggle(call: CallbackQuery, session: AsyncSession) -> None:
    p = await session.get(Plan, int(call.data.split(":")[1]))
    if not p:
        return await call.answer("Topilmadi", show_alert=True)
    p.is_active = not p.is_active
    await log_action(session, call.from_user.id, "plan.toggle", "plan", p.id, {"active": p.is_active})
    await session.flush()
    await show_plan(call.message, session, p.id)
    await call.answer()


@router.callback_query(F.data.startswith("apd:"))
async def delete_plan(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    p = await session.get(Plan, int(parts[1]))
    if not p:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha", callback_data=f"apd:{p.id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"ap:{p.id}")]])
        await call.message.edit_text(f"⚠️ <b>{describe(p)}</b> o'chirilsinmi?", reply_markup=kb)
        return await call.answer()
    used = await session.scalar(select(func.count(Payment.id)).where(Payment.plan_id == p.id))
    if used:  # to'lovlar tarixi buzilmasligi uchun faqat o'chirib qo'yamiz (yashiramiz)
        p.is_active = False
        await log_action(session, call.from_user.id, "plan.hide", "plan", p.id)
        await call.answer("ℹ️ Tarifda to'lovlar bor — o'chirilmadi, faqat to'xtatildi", show_alert=True)
        await session.flush()
        return await show_plan(call.message, session, p.id)
    await session.execute(delete(Plan).where(Plan.id == p.id))
    await log_action(session, call.from_user.id, "plan.delete", "plan", p.id)
    await call.answer("🗑 O'chirildi")
    await show_list(call.message, session, edit=True)


# ---------------------------------------------------------------- tahrirlash

@router.callback_query(F.data.startswith("ape:"))
async def edit_start(call: CallbackQuery, state: FSMContext) -> None:
    _, plan_id, field = call.data.split(":")
    await state.set_state(EditPlan.value)
    await state.update_data(plan_id=int(plan_id), field=field)
    hints = {
        "price": "💰 Yangi narxni yuboring (so'mda, masalan: <code>39000</code>):",
        "days": "📆 Kun sonini yuboring (umrbod uchun <code>0</code>):",
        "name_uz": "✏️ Yangi nomni yuboring (o'zbekcha):",
        "name_ru": "🇷🇺 Yangi nomni yuboring (ruscha):",
        "emoji": "😀 Bitta emoji yuboring:",
    }
    await call.message.answer(hints[field], reply_markup=cancel_kb())
    await call.answer()


def _parse_number(text: str) -> int | None:
    digits = text.replace(" ", "").replace(",", "")
    return int(digits) if digits.isdigit() else None


@router.message(EditPlan.value, F.text)
async def edit_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    data = await state.get_data()
    p = await session.get(Plan, data["plan_id"])
    field = data["field"]
    if not p:
        await state.clear()
        return await message.answer("😕 Topilmadi.")
    if field == "price":
        n = _parse_number(text)
        if not n:
            return await message.answer("⚠️ Narxni raqam bilan yuboring.", reply_markup=cancel_kb())
        p.price = n
    elif field == "days":
        n = _parse_number(text)
        if n is None:
            return await message.answer("⚠️ Kun sonini raqam bilan yuboring.", reply_markup=cancel_kb())
        p.is_lifetime, p.days = (True, None) if n == 0 else (False, n)
    else:
        setattr(p, field, text[:64] if field != "emoji" else text[:8])
    await log_action(session, message.from_user.id, "plan.edit", "plan", p.id, {"field": field})
    await session.flush()
    await state.clear()
    await message.answer(f"✅ Saqlandi: {describe(p)}", reply_markup=section_kb())


# ---------------------------------------------------------------- qo'shish

@router.message(text_is("pl_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddPlan.name_uz)
    await message.answer("✏️ Tarif nomini yuboring (o'zbekcha, masalan: <i>Oylik</i>):", reply_markup=cancel_kb())


@router.message(AddPlan.name_uz, F.text)
async def add_name_uz(message: Message, state: FSMContext) -> None:
    if message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi.", reply_markup=section_kb())
    await state.update_data(name_uz=message.text.strip()[:64])
    await state.set_state(AddPlan.name_ru)
    await message.answer("🇷🇺 Ruscha nomini yuboring:", reply_markup=cancel_kb())


@router.message(AddPlan.name_ru, F.text)
async def add_name_ru(message: Message, state: FSMContext) -> None:
    await state.update_data(name_ru=message.text.strip()[:64])
    await state.set_state(AddPlan.days)
    await message.answer("📆 Necha kunlik? (umrbod uchun <code>0</code> yuboring):", reply_markup=cancel_kb())


@router.message(AddPlan.days, F.text)
async def add_days(message: Message, state: FSMContext) -> None:
    n = _parse_number(message.text)
    if n is None:
        return await message.answer("⚠️ Raqam yuboring.", reply_markup=cancel_kb())
    await state.update_data(days=n)
    await state.set_state(AddPlan.price)
    await message.answer("💰 Narxini yuboring (so'mda):", reply_markup=cancel_kb())


@router.message(AddPlan.price, F.text)
async def add_price(message: Message, state: FSMContext, session: AsyncSession) -> None:
    price = _parse_number(message.text)
    if not price:
        return await message.answer("⚠️ Narxni raqam bilan yuboring.", reply_markup=cancel_kb())
    data = await state.get_data()
    lifetime = data["days"] == 0
    emoji = "👑" if lifetime else ("⚡" if data["days"] == 1 else "📅" if data["days"] <= 7 else "🔥" if data["days"] <= 31 else "🏆")
    sort = int(await session.scalar(select(func.coalesce(func.max(Plan.sort), 0))) or 0) + 1
    plan = Plan(
        name_uz=data["name_uz"], name_ru=data["name_ru"], emoji=emoji, days=None if lifetime else data["days"],
        is_lifetime=lifetime, price=price, sort=sort,
    )
    session.add(plan)
    await session.flush()
    await log_action(session, message.from_user.id, "plan.create", "plan", plan.id)
    await state.clear()
    await message.answer(f"✅ Tarif qo'shildi:\n{describe(plan)}", reply_markup=section_kb())
