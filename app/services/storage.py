"""Videoni storage kanalga joylash (yoki kanaldan forward qilingan videoni bog'lash)."""
from dataclasses import dataclass

from aiogram import Bot
from aiogram.types import Message, MessageOriginChannel

from app.config import settings


class StorageError(Exception):
    """Admin ko'radigan xato matni bilan."""


@dataclass
class StoredVideo:
    chat_id: int
    message_id: int
    unique_id: str | None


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


async def store_video(bot: Bot, message: Message) -> StoredVideo:
    channels = settings.storage_channels
    if not channels:
        raise StorageError("STORAGE_CHANNEL_IDS .env faylida ko'rsatilmagan. Storage kanal ID sini kiriting.")

    origin = message.forward_origin
    # Storage kanaldan forward qilingan bo'lsa — qayta ko'chirmaymiz, to'g'ridan-to'g'ri bog'laymiz
    if isinstance(origin, MessageOriginChannel) and origin.chat.id in channels:
        return StoredVideo(origin.chat.id, origin.message_id, _unique_id(message))

    try:
        copied = await bot.copy_message(channels[0], message.chat.id, message.message_id)
    except Exception as e:  # noqa: BLE001
        raise StorageError(
            f"Videoni storage kanalga ko'chirib bo'lmadi: {e}\n"
            "Bot kanalda admin ekanligini va ID to'g'riligini tekshiring."
        ) from e
    return StoredVideo(channels[0], copied.message_id, _unique_id(message))
