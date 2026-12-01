"""Guruhdagi buyruqlar. Boshqa barcha xabarlar faqat shaxsiy chatda ishlanadi (handlers/__init__.py)."""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.handlers.admin.system import PAYMENT_GROUP_HELLO
from app.services.audit import log_action
from app.services.review import PAYMENT_CHAT_KEY, review_targets
from app.services.roles import has_permission
from app.services.settings_store import set_setting

log = logging.getLogger("kinobot.group")
router = Router(name="group")
router.message.filter(F.chat.type.in_({"group", "supergroup"}))


@router.message(Command("cheklar"))
async def set_payment_group(message: Message, session: AsyncSession) -> None:
    """/cheklar — shu guruhni cheklar guruhi qilish. Faqat superuser yoki «To'lovlar» ruxsati bor admin."""
    if message.from_user is None or not await has_permission(session, message.from_user.id, "payments"):
        return  # begonalarga javob bermaymiz (guruhda shovqin bo'lmasin)
    if await review_targets(session) == [message.chat.id]:
        await message.reply("ℹ️ Bu guruh allaqachon cheklar guruhi.")
        return
    try:  # avval yozib ko'ramiz: bot yoza olmasa cheklar ham yetib bormaydi
        await message.reply(PAYMENT_GROUP_HELLO)
    except TelegramAPIError as e:
        log.warning("Cheklar guruhiga yozib bo'lmadi (%s): %s", message.chat.id, e)
        try:
            await message.bot.send_message(
                message.from_user.id,
                "❌ Guruhga yozib bo'lmadi, cheklar guruhi o'zgartirilmadi. Botni guruhda admin qiling va qayta urinib ko'ring.",
            )
        except TelegramAPIError:
            pass
        return
    await set_setting(session, PAYMENT_CHAT_KEY, str(message.chat.id))
    await log_action(session, message.from_user.id, "payment_group.set", "setting", PAYMENT_CHAT_KEY, {"chat_id": message.chat.id})
