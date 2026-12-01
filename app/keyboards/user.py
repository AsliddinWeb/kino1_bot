from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from app.locales import t


def lang_choice_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=t("uz", "btn_lang_uz"), callback_data="lang:uz"),
                InlineKeyboardButton(text=t("uz", "btn_lang_ru"), callback_data="lang:ru"),
            ]
        ]
    )


def main_menu_kb(lang: str, is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Asosiy menyu: kino qidirish alohida qatorda; do'stlarni taklif qilish va promo-kod — «Profilim» ichida,
    til va boshqa sozlamalar — «Sozlamalar» ichida."""
    rows = [
        [KeyboardButton(text=t(lang, "btn_search"))],
        [KeyboardButton(text=t(lang, "btn_vip")), KeyboardButton(text=t(lang, "btn_profile"))],
        [KeyboardButton(text=t(lang, "btn_settings")), KeyboardButton(text=t(lang, "btn_contact"))],
    ]
    if is_admin:
        rows.append([KeyboardButton(text=t(lang, "btn_admin"))])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)
