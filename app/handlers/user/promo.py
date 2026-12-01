from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.filters import text_is
from app.handlers.user.vip import show_plans
from app.locales import all_langs, t
from app.services import promos
from app.services.vip import money
from app.utils.timefmt import fmt_dt

router = Router(name="user_promo")

MENU_KEYS = ("btn_search", "btn_vip", "btn_profile", "btn_referral", "btn_promo", "btn_lang", "btn_contact", "btn_settings", "btn_admin")
MENU_TEXTS = {x for k in MENU_KEYS for x in all_langs(k)}


class PromoEnter(StatesGroup):
    code = State()


def cancel_kb(lang: str) -> Markup:
    return Markup(inline_keyboard=[[Btn(text=t(lang, "btn_cancel_pay"), callback_data="promo:cancel")]])


async def ask_code(target: Message, state: FSMContext, lang: str) -> None:
    await state.set_state(PromoEnter.code)
    await target.answer(t(lang, "promo_prompt"), reply_markup=cancel_kb(lang))


@router.message(text_is("btn_promo"))
async def promo_button(message: Message, state: FSMContext, lang: str) -> None:
    await ask_code(message, state, lang)


@router.callback_query(F.data == "promo:enter")
async def promo_enter(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    await call.answer()
    await ask_code(call.message, state, lang)


@router.callback_query(F.data == "promo:cancel")
async def promo_cancel(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await call.answer()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t(lang, "promo_cancelled"))


@router.message(PromoEnter.code, F.text)
async def promo_code(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS or text.startswith("/"):
        await state.clear()  # foydalanuvchi boshqa bo'limga o'tdi
        return await message.answer(t(lang, "promo_cancelled"))

    promo, error = await promos.check_code(session, user.id, text)
    if error:
        return await message.answer(t(lang, error), reply_markup=cancel_kb(lang))

    await state.clear()
    if promo.kind == "free_days":
        until = await promos.redeem_free_days(session, user, promo)
        if until is None:  # shu orada limit tugagan
            return await message.answer(t(lang, "promo_exhausted"))
        return await message.answer(t(lang, "promo_free_days", days=promo.value, until=fmt_dt(until)))

    await promos.attach(user.id, promo.id)
    await message.answer(t(lang, "promo_applied", desc=promos.describe(promo, lang, money)))
    await show_plans(message.bot, session, user, lang, message.chat.id)
