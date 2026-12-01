"""Foydalanuvchi sozlamalari. Hozir: til. Yangi sozlamalar shu yerga qo'shiladi."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message

from app.filters import text_is
from app.keyboards.user import lang_choice_kb
from app.locales import t

router = Router(name="user_settings")


def settings_kb(lang: str) -> Markup:
    return Markup(inline_keyboard=[[Btn(text=t(lang, "btn_change_lang"), callback_data="set:lang")]])


@router.message(text_is("btn_settings"))
async def open_settings(message: Message, lang: str) -> None:
    await message.answer(t(lang, "settings_title", language=t(lang, "lang_name")), reply_markup=settings_kb(lang))


@router.callback_query(F.data == "set:lang")
async def choose_language(call: CallbackQuery) -> None:
    """Til tanlash: tanlangach (language.py) menyu yangi tilda qayta chiziladi."""
    await call.message.edit_text(t("uz", "choose_lang"), reply_markup=lang_choice_kb())
    await call.answer()
