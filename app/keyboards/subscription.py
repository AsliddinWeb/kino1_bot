from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup

from app.db.models import RequiredChannel
from app.locales import t


def gate_kb(channels: list[RequiredChannel], lang: str, code: int | None) -> Markup:
    rows = [[Btn(text=t(lang, "btn_sub_vip"), callback_data="vip:plans")]]  # VIP — eng tepada
    for ch in channels:
        if ch.invite_link:
            rows.append([Btn(text=f"📢 {ch.title}", url=ch.invite_link)])
    rows.append([Btn(text=t(lang, "btn_check"), callback_data=f"chk:{code or 0}")])
    return Markup(inline_keyboard=rows)
