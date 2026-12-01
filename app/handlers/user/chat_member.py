from aiogram import Router
from aiogram.types import ChatMemberUpdated
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User

router = Router(name="user_chat_member")


@router.my_chat_member()
async def on_my_chat_member(event: ChatMemberUpdated, session: AsyncSession) -> None:
    """Foydalanuvchi botni bloklasa/blokdan chiqarsa belgilab qo'yamiz (broadcast uchun)."""
    if event.chat.type != "private":
        return
    user = await session.get(User, event.from_user.id)
    if user:
        user.is_blocked = event.new_chat_member.status in ("kicked", "left")
