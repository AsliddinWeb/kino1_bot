from urllib.parse import quote

from aiogram import Router
from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.filters import text_is
from app.locales import t
from app.services import referrals

router = Router(name="user_referral")


@router.message(text_is("btn_referral"))
async def referral_screen(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    days = await referrals.bonus_days(session)
    if days <= 0:
        return await message.answer(t(lang, "ref_disabled"))
    me = await message.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{user.id}"
    count, bonus = await referrals.user_stats(session, user.id)
    share = f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(t(lang, 'ref_share_text'))}"
    kb = Markup(inline_keyboard=[[Btn(text=t(lang, "btn_share"), url=share)]])
    await message.answer(t(lang, "ref_info", days=days, link=link, count=count, bonus=bonus), reply_markup=kb)
