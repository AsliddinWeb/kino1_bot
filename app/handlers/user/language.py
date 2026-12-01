from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services import texts
from app.services.delivery import open_code
from app.filters import text_is
from app.keyboards.user import lang_choice_kb, main_menu_kb
from app.locales import t

router = Router(name="user_language")


@router.message(text_is("btn_lang"))
async def ask_language(message: Message) -> None:
    await message.answer(t("uz", "choose_lang"), reply_markup=lang_choice_kb())


@router.callback_query(F.data.in_({"lang:uz", "lang:ru"}))
async def set_language(
    call: CallbackQuery, session: AsyncSession, user: User, is_admin: bool, state: FSMContext
) -> None:
    first_time = user.lang is None
    user.lang = call.data.split(":")[1]
    await call.message.edit_text(t(user.lang, "lang_set"))
    text = await texts.welcome(session, user.lang, call.from_user.full_name) if first_time else t(user.lang, "main_menu")
    await call.message.answer(text, reply_markup=main_menu_kb(user.lang, is_admin))
    # Deep-linkdan kelgan kod bo'lsa — 2-bosqichda shu yerda yuboriladi
    data = await state.get_data()
    await call.answer()
    if first_time and data.get("pending_code"):
        await open_code(call.bot, session, user, user.lang, call.message.chat.id, data["pending_code"])
        await state.clear()
