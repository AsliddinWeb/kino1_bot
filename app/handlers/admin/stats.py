"""Admin: statistika (matnlar faqat o'zbekcha)."""
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.filters import HasPerm, text_is
from app.services import stats

router = Router(name="admin_stats")
router.message.filter(HasPerm("stats"))
router.callback_query.filter(HasPerm("stats"))


def period_kb(current: str) -> Markup:
    row = [Btn(text=("• " if key == current else "") + label, callback_data=f"st:{key}") for key, label in stats.PERIODS.items()]
    return Markup(inline_keyboard=[row[:2], row[2:]])


@router.message(text_is("adm_stats"))
async def open_stats(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer(await stats.collect(session, "today"), reply_markup=period_kb("today"))


@router.callback_query(F.data.startswith("st:"))
async def switch_period(call: CallbackQuery, session: AsyncSession) -> None:
    period = call.data.split(":")[1]
    if period not in stats.PERIODS:
        return await call.answer()
    try:
        await call.message.edit_text(await stats.collect(session, period), reply_markup=period_kb(period))
    except TelegramBadRequest:
        pass  # o'sha davr qayta bosilsa matn o'zgarmaydi
    await call.answer()
