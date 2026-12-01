from aiogram import Router
from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.filters import text_is
from app.locales import t
from app.services.settings_store import get_contact
from app.utils.timefmt import fmt_dt

router = Router(name="user_menu")


@router.message(text_is("btn_search"))
async def search_hint(message: Message, lang: str) -> None:
    await message.answer(t(lang, "ask_code"))


@router.message(text_is("btn_profile"))
async def profile(message: Message, user: User, lang: str) -> None:
    if user.is_lifetime:
        vip = t(lang, "vip_lifetime")
    else:
        vip = t(lang, "vip_active") if user.is_vip else t(lang, "vip_inactive")
    until = fmt_dt(user.vip_until) if user.is_vip and not user.is_lifetime else None
    await message.answer(
        t(
            lang,
            "profile",
            id=user.id,
            vip=vip,
            until=until or t(lang, "no_date"),
            language=t(lang, "lang_name"),
            joined=fmt_dt(user.created_at, with_time=False),
        ),
        reply_markup=Markup(
            inline_keyboard=[
                [Btn(text=t(lang, "btn_referral"), callback_data="ref:open")],
                [Btn(text=t(lang, "btn_promo"), callback_data="promo:enter")],
            ]
        ),
    )


@router.message(text_is("btn_contact"))
async def contact(message: Message, session: AsyncSession, lang: str) -> None:
    await message.answer(t(lang, "contact", contact=await get_contact(session)))


@router.message()
async def fallback(message: Message, lang: str) -> None:
    await message.answer(t(lang, "unknown"))
