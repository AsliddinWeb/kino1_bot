"""Video sifati (360p … 2160p): yozuvi va videodan avtomatik aniqlash."""
import re

from aiogram.types import Message

QUALITIES = (360, 480, 720, 1080, 2160)


def detect_quality(message: Message) -> int:
    """Sifatni video o'lchamidan, bo'lmasa fayl nomi yoki izohdagi «720p» dan aniqlaydi. Aniqlanmasa 0."""
    v = message.video
    if v:
        long_side, short_side = max(v.width, v.height), min(v.width, v.height)
        # Keng ekranli kinoda balandlik kichik bo'ladi (1920x800 ham 1080p), shuning uchun enini ham hisoblaymiz
        lines = max(short_side, round(long_side * 9 / 16))
        if lines >= 240:
            return min(QUALITIES, key=lambda q: abs(q - lines))
    media = v or message.document
    for text in (getattr(media, "file_name", None), message.caption):
        m = re.search(r"(?<!\d)(360|480|720|1080|2160)\s*[pр]", text or "", re.IGNORECASE)   # p — lotin yoki kirill
        if m:
            return int(m.group(1))
    return 0
