from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services import ads, texts
from app.services.delivery import open_code
from app.keyboards.user import lang_choice_kb, main_menu_kb
from app.locales import t
from app.utils.start_payload import parse_start_payload

router = Router(name="user_start")


@router.message(CommandStart())
async def cmd_start(
    message: Message, session: AsyncSession, user: User, lang: str, is_admin: bool, state: FSMContext
) -> None:
    await state.clear()
    payload = parse_start_payload(message.text)

    # Instagram deep-link (m1234): kodni eslab qolamiz, til tanlangach / tekshiruvdan keyin yuboriladi
    if payload.movie_code:
        await state.update_data(pending_code=payload.movie_code)

    if user.lang is None:
        await message.answer(t("uz", "choose_lang"), reply_markup=lang_choice_kb())
        return

    await message.answer(
        await texts.welcome(session, lang, message.from_user.full_name),
        reply_markup=main_menu_kb(lang, is_admin),
    )
    if payload.movie_code:
        await open_code(message.bot, session, user, lang, message.chat.id, payload.movie_code)
        await state.clear()
    else:
        await ads.show_ad(message.bot, session, user, lang, message.chat.id, "menu")
