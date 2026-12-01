from urllib.parse import quote

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.filters import text_is
from app.locales import t
from app.services import referrals

router = Router(name="user_referral")


async def show_referral(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    days = await referrals.bonus_days(session)
    if days <= 0:
        return await message.answer(t(lang, "ref_disabled"))
    me = await message.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{user.id}"
    count, bonus = await referrals.user_stats(session, user.id)
    share = f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(t(lang, 'ref_share_text'))}"
    kb = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_share"), url=share)]])
    await message.answer(t(lang, "ref_info", days=days, link=link, count=count, bonus=bonus), reply_markup=kb)


@router.message(text_is("btn_referral"))  # eski klaviaturadagi tugma ham ishlayveradi
async def referral_screen(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    await show_referral(message, session, user, lang)


@router.callback_query(F.data == "ref:open")  # «Profilim» ichidagi tugma
async def referral_callback(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await call.answer()
    await show_referral(call.message, session, user, lang)
