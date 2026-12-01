import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ChatJoinRequest, ChatMemberUpdated
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import JoinRequest, RequiredChannel, User
from app.keyboards.subscription import gate_kb
from app.locales import t
from app.services.channels import missing_channels
from app.services.delivery import open_code

log = logging.getLogger("kinobot.subscription")
router = Router(name="user_subscription")


@router.callback_query(F.data.startswith("chk:"))
async def check_subscription(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    code = int(call.data.split(":")[1] or 0)
    missing = [] if user.is_vip else await missing_channels(call.bot, session, user.id)

    if missing:
        await call.answer(t(lang, "sub_not_yet"), show_alert=True)
        try:  # faqat qolgan kanallarni ko'rsatamiz
            await call.message.edit_reply_markup(reply_markup=gate_kb(missing, lang, code))
        except TelegramAPIError:
            pass  # ro'yxat o'zgarmagan bo'lsa Telegram xato qaytaradi
        return

    await call.answer()
    try:
        await call.message.delete()
    except TelegramAPIError:
        pass
    if code:
        await open_code(call.bot, session, user, lang, call.message.chat.id, code)
    else:
        await call.message.answer(t(lang, "sub_thanks"))


@router.chat_join_request()
async def on_join_request(event: ChatJoinRequest, session: AsyncSession) -> None:
    """Zayavkali kanalga so'rov yuborganlarni eslab qolamiz — ular obuna bo'lgan hisoblanadi."""
    is_required = await session.scalar(select(RequiredChannel.id).where(RequiredChannel.chat_id == event.chat.id))
    if is_required is None:
        return
    exists = await session.scalar(
        select(JoinRequest.id).where(JoinRequest.user_id == event.from_user.id, JoinRequest.chat_id == event.chat.id)
    )
    if exists is None:
        session.add(JoinRequest(user_id=event.from_user.id, chat_id=event.chat.id))


@router.chat_member()
async def on_chat_member(event: ChatMemberUpdated, session: AsyncSession) -> None:
    """Foydalanuvchi kanaldan chiqib ketsa, eski zayavkasi obuna hisoblanmasin."""
    if event.new_chat_member.status in ("left", "kicked"):
        await session.execute(
            delete(JoinRequest).where(
                JoinRequest.user_id == event.new_chat_member.user.id, JoinRequest.chat_id == event.chat.id
            )
        )
