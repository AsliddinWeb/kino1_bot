from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.keyboards.subscription import gate_kb
from app.locales import t
from app.services.channels import missing_channels


async def passes_subscription_gate(
    session: AsyncSession, bot: Bot, user: User, lang: str, chat_id: int, pending_code: int | None = None
) -> bool:
    """Majburiy obuna darvozasi. VIP har doim o'tadi.

    A'zo bo'lmagan kanallar bo'lsa: VIP taklifi (tepada) + kanallar + "Tekshirish" tugmasi
    yuboriladi va False qaytariladi. pending_code "Tekshirish" bosilgach qayta ishlatiladi.
    """
    if user.is_vip:
        return True
    missing = await missing_channels(bot, session, user.id)
    if not missing:
        return True
    await bot.send_message(chat_id, t(lang, "sub_required"), reply_markup=gate_kb(missing, lang, pending_code))
    return False
