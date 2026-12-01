"""Foydalanuvchi sozlamalari: til, eslatmalar. Yangi sozlamalar shu yerga qo'shiladi."""
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message

from app.db.models import User
from app.filters import text_is
from app.keyboards.user import lang_choice_kb
from app.locales import t

router = Router(name="user_settings")


def settings_view(user: User, lang: str) -> tuple[str, Markup]:
    text = t(
        lang, "settings_title", language=t(lang, "lang_name"),
        notify=t(lang, "notify_on" if user.notify_reminders else "notify_off"),
    ) + "\n\n" + t(lang, "notify_hint")
    kb = Markup(
        inline_keyboard=[
            [Btn(text=t(lang, "btn_change_lang"), callback_data="set:lang")],
            [Btn(text=t(lang, "btn_notify_off" if user.notify_reminders else "btn_notify_on"), callback_data="set:notify")],
        ]
    )
    return text, kb


@router.message(text_is("btn_settings"))
async def open_settings(message: Message, user: User, lang: str) -> None:
    text, kb = settings_view(user, lang)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "set:lang")
async def choose_language(call: CallbackQuery) -> None:
    """Til tanlash: tanlangach (language.py) menyu yangi tilda qayta chiziladi."""
    await call.message.edit_text(t("uz", "choose_lang"), reply_markup=lang_choice_kb())
    await call.answer()


@router.callback_query(F.data == "set:notify")
async def toggle_notify(call: CallbackQuery, user: User, lang: str) -> None:
    user.notify_reminders = not user.notify_reminders
    text, kb = settings_view(user, lang)
    try:
        await call.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await call.answer(t(lang, "notify_on" if user.notify_reminders else "notify_off"))
