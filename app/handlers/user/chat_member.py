import logging

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatMemberUpdated, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import StorageChannel, User
from app.services import storage
from app.services.review import PAYMENT_CHAT_KEY, review_targets
from app.services.settings_store import set_setting
from app.utils.text import esc

log = logging.getLogger("kinobot.chat_member")
router = Router(name="user_chat_member")

ADMIN_STATUSES = ("administrator", "creator")


async def _notify_superusers(bot: Bot, text: str, markup: Markup | None = None) -> None:
    for admin_id in settings.superusers:
        try:
            await bot.send_message(admin_id, text, reply_markup=markup)
        except TelegramAPIError:
            pass


async def _on_channel_change(event: ChatMemberUpdated, session: AsyncSession, is_admin: bool) -> None:
    """Bot kanalga admin qilinsa — storage sifatida qo'shishni taklif qiladi; kanaldan chiqarilsa — ogohlantiradi."""
    new, old = event.new_chat_member.status, event.old_chat_member.status
    known = await session.scalar(select(StorageChannel).where(StorageChannel.chat_id == event.chat.id))

    if new in ADMIN_STATUSES and old not in ADMIN_STATUSES:
        # Faqat admin qo'shganda taklif qilamiz (begona odam botni o'z kanaliga qo'shib, spam qilmasin)
        if not is_admin or (known and known.is_active):
            return
        kb = Markup(
            inline_keyboard=[
                [Btn(text="🗄 Storage sifatida qo'shish", callback_data=f"sca:{event.chat.id}")],
                [Btn(text="❌ Yo'q", callback_data="scn")],
            ]
        )
        await _notify_superusers(
            event.bot,
            f"🗄 Bot <b>{esc(event.chat.title)}</b> kanaliga admin qilindi.\n\n"
            "Bu kanalni videolar saqlanadigan <b>storage</b> kanal sifatida qo'shaymi?\n"
            "(Majburiy obuna kanali bo'lsa — «📢 Kanallar» bo'limidan qo'shing.)",
            kb,
        )
    elif new not in ADMIN_STATUSES and old in ADMIN_STATUSES and known and known.is_active:
        # Bot storage kanaldan chiqarildi yoki adminligi olindi: yangi videolar unga tushmasin
        known.is_active = False
        known.is_default = False
        await session.flush()
        await storage.ensure_default(session)
        await _notify_superusers(
            event.bot,
            f"⚠️ <b>{esc(known.title)}</b> storage kanalida botning adminligi olib tashlandi.\n"
            "Kanal ro'yxatda to'xtatildi. Undagi videolar yuborilmay qolishi mumkin — "
            "botni kanalga qaytarib, «🗄 Storage kanallar» dan yoqing.",
        )


MEMBER_STATUSES = ("member", "administrator", "creator", "restricted")


async def _on_group_change(event: ChatMemberUpdated, session: AsyncSession, is_admin: bool) -> None:
    """Bot guruhga qo'shilsa — cheklar guruhi qilishni taklif qiladi; cheklar guruhidan chiqarilsa —
    cheklar superuserlarning shaxsiy chatiga o'tadi."""
    new, old = event.new_chat_member.status, event.old_chat_member.status
    is_current = await review_targets(session) == [event.chat.id]
    if new in MEMBER_STATUSES and old not in MEMBER_STATUSES:
        if not is_admin or is_current:  # faqat admin qo'shganda (begona guruhlar spam qilmasin)
            return
        kb = Markup(
            inline_keyboard=[
                [Btn(text="✅ Cheklar guruhi qilish", callback_data=f"pgset:{event.chat.id}")],
                [Btn(text="❌ Yo'q", callback_data="pgno")],
            ]
        )
        await _notify_superusers(
            event.bot,
            f"🧾 Bot <b>{esc(event.chat.title)}</b> guruhiga qo'shildi.\n\n"
            "To'lov cheklari shu guruhga tushsinmi? Guruhdagi bot adminlari ✅/❌ tugmalarini bosa oladi.",
            kb,
        )
    elif new not in MEMBER_STATUSES and old in MEMBER_STATUSES and is_current:
        await set_setting(session, PAYMENT_CHAT_KEY, "0")
        await _notify_superusers(
            event.bot,
            f"⚠️ Bot cheklar guruhidan (<b>{esc(event.chat.title)}</b>) chiqarildi.\n"
            "Endi cheklar sizning shaxsiy chatingizga tushadi. Botni guruhga qaytarsangiz, yana taklif qilaman.",
        )


@router.my_chat_member()
async def on_my_chat_member(event: ChatMemberUpdated, session: AsyncSession, is_admin: bool = False) -> None:
    if event.chat.type == "channel":
        return await _on_channel_change(event, session, is_admin)
    if event.chat.type in ("group", "supergroup"):
        return await _on_group_change(event, session, is_admin)
    if event.chat.type != "private":
        return
    # Foydalanuvchi botni bloklasa/blokdan chiqarsa belgilab qo'yamiz (broadcast uchun)
    user = await session.get(User, event.from_user.id)
    if user:
        user.is_blocked = event.new_chat_member.status in ("kicked", "left")
