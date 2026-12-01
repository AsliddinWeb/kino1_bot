"""Admin paneldan o'zgartiriladigan matnlar."""
from sqlalchemy.ext.asyncio import AsyncSession

from app.locales import t
from app.services.settings_store import get_setting
from app.utils.text import esc


async def welcome(session: AsyncSession, lang: str, name: str) -> str:
    """Salomlashuv matni: admin yozgan bo'lsa shu, aks holda standart. {name} — foydalanuvchi ismi."""
    raw = await get_setting(session, f"text_welcome_{lang}", "")
    if raw:
        try:
            return raw.format(name=esc(name))
        except (KeyError, IndexError, ValueError):
            pass  # noto'g'ri shablon bo'lsa, standart matn
    return t(lang, "welcome", name=esc(name))
