"""Storage kanallar: ro'yxat, asosiy kanal, zaxiraga o'tish, videoni joylash.

Kanallar admin paneldan boshqariladi (jadval `storage_channels`). `.env` dagi STORAGE_CHANNEL_IDS faqat
birinchi ishga tushishda boshlang'ich ro'yxat sifatida o'qiladi. Har bir video o'zi qaysi kanalda
turganini (`VideoFile.storage_chat_id`) saqlaydi, shuning uchun kanallar soni cheklanmagan.
"""
import logging
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, MessageOriginChannel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import StorageChannel
from app.db.session import session_factory
from app.utils.text import esc

log = logging.getLogger("kinobot.storage")

NO_STORAGE = (
    "Storage kanal qo'shilmagan. «🎬 Kinolar → 🗄 Storage kanallar» bo'limida kanal qo'shing "
    "(bot kanalda admin bo'lishi shart)."
)


class StorageError(Exception):
    """Admin ko'radigan xato matni bilan."""


@dataclass
class StoredVideo:
    chat_id: int
    message_id: int
    unique_id: str | None
    channel_title: str = ""
    fallback: bool = False   # asosiy kanal ishlamadi, zaxira kanalga saqlandi


# ---------------------------------------------------------------- kanallar ro'yxati

async def list_channels(session: AsyncSession) -> list[StorageChannel]:
    return list(
        (await session.scalars(select(StorageChannel).order_by(StorageChannel.is_default.desc(), StorageChannel.id))).all()
    )


async def active_channels(session: AsyncSession) -> list[StorageChannel]:
    """Faol kanallar; asosiy kanal birinchi."""
    return [c for c in await list_channels(session) if c.is_active]


async def ensure_default(session: AsyncSession) -> None:
    """Faol asosiy kanal bo'lmasa, birinchi faol kanalni asosiy qiladi."""
    channels = await list_channels(session)
    active = [c for c in channels if c.is_active]
    if not active or any(c.is_default for c in active):
        return
    await session.execute(update(StorageChannel).values(is_default=False))
    active[0].is_default = True
    await session.flush()


async def add_channel(session: AsyncSession, chat_id: int, title: str) -> StorageChannel:
    existing = await session.scalar(select(StorageChannel).where(StorageChannel.chat_id == chat_id))
    if existing:
        existing.is_active, existing.title = True, title or existing.title
        channel = existing
    else:
        channel = StorageChannel(chat_id=chat_id, title=title or str(chat_id))
        session.add(channel)
    await session.flush()
    await ensure_default(session)
    return channel


async def set_default(session: AsyncSession, channel_id: int) -> None:
    await session.execute(update(StorageChannel).values(is_default=False))
    await session.execute(
        update(StorageChannel).where(StorageChannel.id == channel_id).values(is_default=True, is_active=True)
    )
    await session.flush()


async def seed_from_env(bot: Bot | None = None) -> int:
    """.env dagi STORAGE_CHANNEL_IDS ni jadvalga qo'shadi (mavjudlari o'tkazib yuboriladi)."""
    added = 0
    async with session_factory() as session:
        known = {c.chat_id for c in await list_channels(session)}
        for chat_id in settings.storage_channels:
            if chat_id in known:
                continue
            title = f"Kanal {chat_id}"
            if bot is not None:
                try:
                    title = (await bot.get_chat(chat_id)).title or title
                except TelegramAPIError:
                    pass
            await add_channel(session, chat_id, title)
            added += 1
        await session.commit()
    return added


# ---------------------------------------------------------------- joylash

def is_video_message(message: Message) -> bool:
    if message.video:
        return True
    doc = message.document
    return bool(doc and doc.mime_type and doc.mime_type.startswith("video/"))


def _unique_id(message: Message) -> str | None:
    if message.video:
        return message.video.file_unique_id
    if message.document:
        return message.document.file_unique_id
    return None


async def copy_to_storage(bot: Bot, session: AsyncSession, message: Message) -> tuple[StorageChannel, int, bool]:
    """Xabarni asosiy storage kanalga ko'chiradi; u ishlamasa, boshqa faol kanallarga urinadi.

    Qaytaradi: (kanal, kanaldagi xabar ID si, zaxira kanal ishlatildimi).
    """
    channels = await active_channels(session)
    if not channels:
        raise StorageError(NO_STORAGE)
    errors = []
    for i, ch in enumerate(channels):
        try:
            copied = await bot.copy_message(ch.chat_id, message.chat.id, message.message_id)
        except TelegramAPIError as e:
            log.warning("Storage kanalga ko'chirib bo'lmadi (%s / %s): %s", ch.title, ch.chat_id, e)
            errors.append(f"• {esc(ch.title)}: {esc(e)}")
            continue
        return ch, copied.message_id, i > 0
    raise StorageError(
        "Hech bir storage kanalga ko'chirib bo'lmadi:\n" + "\n".join(errors)
        + "\n\nBot kanallarda admin ekanini tekshiring («🗄 Storage kanallar» → 🧪 Tekshirish)."
    )


async def store_video(bot: Bot, session: AsyncSession, message: Message) -> StoredVideo:
    """Videoni saqlaydi.

    Storage kanaldan forward qilingan bo'lsa (masalan, katta fayl kanalga qo'lda yuklangan) — qayta
    ko'chirmasdan o'sha postga bog'laydi. Aks holda asosiy kanalga ko'chiradi.
    """
    origin = message.forward_origin
    if isinstance(origin, MessageOriginChannel):
        for ch in await active_channels(session):
            if ch.chat_id == origin.chat.id:
                return StoredVideo(ch.chat_id, origin.message_id, _unique_id(message), ch.title)
    channel, message_id, fallback = await copy_to_storage(bot, session, message)
    return StoredVideo(channel.chat_id, message_id, _unique_id(message), channel.title, fallback)
