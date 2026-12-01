"""Admin: to'lov kartalari (Humo / Uzcard / Uzum Bank ...) — matnlar faqat o'zbekcha."""
import re

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Card
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services.audit import log_action
from app.states.billing import AddCard
from app.utils.text import esc

router = Router(name="admin_cards")
router.message.filter(HasPerm("cards"))
router.callback_query.filter(HasPerm("cards"))


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "cd_add")), KeyboardButton(text=t("uz", "cd_list"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="cdcancel")]])


def format_number(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))


@router.message(text_is("adm_cards"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("💳 <b>To'lov kartalari</b>", reply_markup=section_kb())
    await show_list(message, session)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "cdcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


@router.message(text_is("cd_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    cards = list((await session.scalars(select(Card).order_by(Card.sort, Card.id))).all())
    if not cards:
        text, markup = "📭 Kartalar yo'q. <b>➕ Karta qo'shish</b> tugmasini bosing.", None
    else:
        text = "📋 <b>Kartalar:</b>\n\n" + "\n\n".join(
            f"{'✅' if c.is_active else '⏸'} <b>{esc(c.bank_name)}</b>\n<code>{esc(c.number)}</code>\n👤 {esc(c.holder)}" for c in cards
        )
        markup = Markup(
            inline_keyboard=[
                [
                    Btn(text=f"{'⏸' if c.is_active else '▶️'} {c.bank_name}", callback_data=f"cdx:{c.id}"),
                    Btn(text="🗑", callback_data=f"cdd:{c.id}"),
                ]
                for c in cards
            ]
        )
    if edit:
        await target.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("cdx:"))
async def toggle(call: CallbackQuery, session: AsyncSession) -> None:
    card = await session.get(Card, int(call.data.split(":")[1]))
    if not card:
        return await call.answer("Topilmadi", show_alert=True)
    card.is_active = not card.is_active
    await log_action(session, call.from_user.id, "card.toggle", "card", card.id, {"active": card.is_active})
    await session.flush()
    await show_list(call.message, session, edit=True)
    await call.answer("✅ Yoqildi" if card.is_active else "⏸ To'xtatildi")


@router.callback_query(F.data.startswith("cdd:"))
async def delete_card(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    card = await session.get(Card, int(parts[1]))
    if not card:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha", callback_data=f"cdd:{card.id}:ok"), Btn(text="🚫 Yo'q", callback_data="cdlist")]])
        await call.message.edit_text(f"⚠️ <b>{esc(card.bank_name)}</b> <code>{esc(card.number)}</code> o'chirilsinmi?", reply_markup=kb)
        return await call.answer()
    await session.execute(delete(Card).where(Card.id == card.id))
    await log_action(session, call.from_user.id, "card.delete", "card", card.id)
    await call.answer("🗑 O'chirildi")
    await show_list(call.message, session, edit=True)


@router.callback_query(F.data == "cdlist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, edit=True)
    await call.answer()


# ---------------------------------------------------------------- qo'shish

@router.message(text_is("cd_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddCard.bank)
    await message.answer("🏦 Bank/karta turi nomini yuboring (masalan: <i>Humo</i>, <i>Uzcard</i>, <i>Uzum Bank</i>):", reply_markup=cancel_kb())


@router.message(AddCard.bank, F.text)
async def add_bank(message: Message, state: FSMContext) -> None:
    if message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi.", reply_markup=section_kb())
    await state.update_data(bank=message.text.strip()[:64])
    await state.set_state(AddCard.number)
    await message.answer("🔢 Karta raqamini yuboring:", reply_markup=cancel_kb())


@router.message(AddCard.number, F.text)
async def add_number(message: Message, state: FSMContext) -> None:
    digits = re.sub(r"\D", "", message.text)
    if not 12 <= len(digits) <= 19:
        return await message.answer("⚠️ Karta raqami noto'g'ri (12–19 ta raqam bo'lishi kerak).", reply_markup=cancel_kb())
    await state.update_data(number=format_number(digits))
    await state.set_state(AddCard.holder)
    await message.answer("👤 Karta egasining ism-familiyasini yuboring:", reply_markup=cancel_kb())


@router.message(AddCard.holder, F.text)
async def add_holder(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    sort = int(await session.scalar(select(func.coalesce(func.max(Card.sort), 0))) or 0) + 1
    card = Card(bank_name=data["bank"], number=data["number"], holder=message.text.strip()[:128], sort=sort)
    session.add(card)
    await session.flush()
    await log_action(session, message.from_user.id, "card.create", "card", card.id)
    await state.clear()
    await message.answer(
        f"✅ Karta qo'shildi:\n💳 <b>{esc(card.bank_name)}</b>\n<code>{esc(card.number)}</code>\n👤 {esc(card.holder)}",
        reply_markup=section_kb(),
    )
