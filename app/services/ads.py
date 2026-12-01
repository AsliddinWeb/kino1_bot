"""Reklama: tanlash, ko'rsatish, hisoblash. Reklama faqat VIP bo'lmagan foydalanuvchilarga ko'rsatiladi."""
import hashlib
import hmac
import logging
import random
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Ad, AdView, User
from app.redis_client import get_redis

log = logging.getLogger("kinobot.ads")

PLACEMENTS = {"after_movie": "🎬 Kinodan keyin", "menu": "🏠 Menyuda", "card": "📌 Kino kartasida"}
STATUS_LABEL = {"active": "▶️ faol", "paused": "⏸ to'xtatilgan", "finished": "🏁 tugagan"}


# ---------------------------------------------------------------- bosishni hisoblash (redirect)

def _key() -> bytes:
    return (settings.webhook_secret or settings.bot_token).encode()


def sign(ad_id: int, idx: int, user_id: int) -> str:
    return hmac.new(_key(), f"{ad_id}:{idx}:{user_id}".encode(), hashlib.sha256).hexdigest()[:16]


def tracked_url(ad: Ad, idx: int, user_id: int) -> str:
    direct = ad.buttons[idx]["url"]
    if not settings.webhook_base_url:
        return direct  # lokal rejim: bosishlar hisoblanmaydi
    return f"{settings.webhook_base_url.rstrip('/')}/r/{ad.id}/{idx}/{user_id}?s={sign(ad.id, idx, user_id)}"


def build_markup(ad: Ad, user_id: int) -> Markup | None:
    rows = [[Btn(text=b["text"], url=tracked_url(ad, i, user_id))] for i, b in enumerate(ad.buttons or [])]
    return Markup(inline_keyboard=rows) if rows else None


# ---------------------------------------------------------------- tanlash

def _today() -> str:
    return datetime.now(settings.tz).strftime("%Y%m%d")


async def _candidates(session: AsyncSession, lang: str, placement: str) -> list[Ad]:
    now = datetime.now(timezone.utc)
    return list(
        (
            await session.scalars(
                select(Ad).where(
                    Ad.status == "active",
                    Ad.placement == placement,
                    Ad.lang.in_(("all", lang)),
                    or_(Ad.starts_at.is_(None), Ad.starts_at <= now),
                    or_(Ad.ends_at.is_(None), Ad.ends_at > now),
                    or_(Ad.max_views.is_(None), Ad.views < Ad.max_views),
                )
            )
        ).all()
    )


async def pick(session: AsyncSession, user: User, lang: str, placement: str) -> Ad | None:
    """Foydalanuvchiga mos reklamani tanlaydi (chastota va og'irlik hisobga olinadi)."""
    if user.is_vip:
        return None
    ads = await _candidates(session, lang, placement)
    if not ads:
        return None
    redis = get_redis()
    opportunity = await redis.incr(f"adn:{user.id}:{placement}")  # nechanchi imkoniyat
    eligible = []
    for ad in ads:
        if opportunity % max(ad.freq_every_n, 1) != 0:
            continue
        if ad.freq_per_day:
            shown = await redis.get(f"adday:{ad.id}:{user.id}:{_today()}")
            if shown and int(shown) >= ad.freq_per_day:
                continue
        eligible.append(ad)
    if not eligible:
        return None
    return random.choices(eligible, weights=[max(a.weight, 1) for a in eligible], k=1)[0]


async def record_view(session: AsyncSession, ad: Ad, user_id: int) -> bool:
    """Ko'rsatishni atomik hisoblaydi; limit tugagan bo'lsa False."""
    res = await session.execute(
        update(Ad)
        .where(Ad.id == ad.id, Ad.status == "active", or_(Ad.max_views.is_(None), Ad.views < Ad.max_views))
        .values(views=Ad.views + 1)
        .returning(Ad.views, Ad.max_views)
    )
    row = res.first()
    if row is None:
        return False
    views, max_views = row
    if max_views is not None and views >= max_views:
        await session.execute(update(Ad).where(Ad.id == ad.id).values(status="finished"))
    session.add(AdView(ad_id=ad.id, user_id=user_id))
    redis = get_redis()
    key = f"adday:{ad.id}:{user_id}:{_today()}"
    await redis.incr(key)
    await redis.expire(key, 2 * 86400)
    return True


# ---------------------------------------------------------------- ko'rsatish

async def show_ad(bot: Bot, session: AsyncSession, user: User, lang: str, chat_id: int, placement: str) -> bool:
    """Xabar ko'rinishidagi reklamani (kinodan keyin / menyuda) yuboradi."""
    ad = await pick(session, user, lang, placement)
    if ad is None or not await record_view(session, ad, user.id):
        return False
    try:
        await bot.copy_message(
            chat_id, ad.content_chat_id, ad.content_message_id, reply_markup=build_markup(ad, user.id), protect_content=True
        )
        return True
    except TelegramAPIError as e:
        log.error("Reklama #%s yuborilmadi: %s — to'xtatildi", ad.id, e)
        ad.status = "paused"  # manba xabar o'chib ketgan bo'lishi mumkin; har safar xato bermasin
        return False


async def card_markup(session: AsyncSession, user: User, lang: str) -> Markup | None:
    """Kino kartasi ostidagi sponsor tugmalari."""
    ad = await pick(session, user, lang, "card")
    if ad is None or not await record_view(session, ad, user.id):
        return None
    return build_markup(ad, user.id)


async def finish_expired(session: AsyncSession) -> int:
    """Muddati o'tgan faol reklamalarni 'tugagan' qiladi."""
    res = await session.execute(
        update(Ad).where(Ad.status == "active", Ad.ends_at.is_not(None), Ad.ends_at <= datetime.now(timezone.utc))
        .values(status="finished").returning(Ad.id)
    )
    return len(res.all())
