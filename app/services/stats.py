"""Statistika: foydalanuvchilar, ko'rishlar, daromad, manbalar, reklama, VIP-kino qulfi voronkasi."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import AdClick, AdView, Ban, Movie, Payment, Plan, Referral, User, ViewLog
from app.redis_client import get_redis
from app.services.vip import money
from app.utils.text import esc

PERIODS = {"today": "📅 Bugun", "7d": "📆 7 kun", "30d": "🗓 30 kun", "all": "♾ Hammasi"}
LOCK_TTL = 100 * 86400
LOCK_WINDOW_DAYS = 90


def period_start(period: str) -> datetime | None:
    now = datetime.now(settings.tz)
    if period == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    if period == "7d":
        return (now - timedelta(days=7)).astimezone(timezone.utc)
    if period == "30d":
        return (now - timedelta(days=30)).astimezone(timezone.utc)
    return None


# ---- VIP-kino qulfi: Redis to'plamlari (kunlik, 100 kun saqlanadi)

def _lock_key(day: datetime) -> str:
    return f"vipl:{day.astimezone(settings.tz):%Y%m%d}"


async def note_vip_lock(user_id: int) -> None:
    """Bepul foydalanuvchi VIP-kino qulfini ko'rdi — voronka uchun eslab qolamiz."""
    redis = get_redis()
    key = _lock_key(datetime.now(timezone.utc))
    await redis.sadd(key, user_id)
    await redis.expire(key, LOCK_TTL)


async def _locked_users(start: datetime | None) -> set[int]:
    redis = get_redis()
    now = datetime.now(timezone.utc)
    first = start or (now - timedelta(days=LOCK_WINDOW_DAYS))
    keys, day = [], first
    while day.astimezone(settings.tz).date() <= now.astimezone(settings.tz).date():
        keys.append(_lock_key(day))
        day += timedelta(days=1)
    members = await redis.sunion(keys) if keys else set()
    return {int(m) for m in members}


def _since(column, start: datetime | None) -> list:
    return [column >= start] if start else []


async def collect(session: AsyncSession, period: str) -> str:
    start = period_start(period)
    now = datetime.now(timezone.utc)
    vip_clause = or_(User.is_lifetime.is_(True), User.vip_until > now)
    count = lambda col, *where: select(func.count(col)).where(*where)  # noqa: E731

    total = await session.scalar(count(User.id)) or 0
    new = await session.scalar(count(User.id, *_since(User.created_at, start))) or 0
    active = await session.scalar(count(User.id, *_since(User.last_active, start))) or 0
    blocked = await session.scalar(count(User.id, User.is_blocked.is_(True))) or 0
    banned = await session.scalar(count(Ban.id, Ban.is_active.is_(True), or_(Ban.expires_at.is_(None), Ban.expires_at > now))) or 0
    vip_now = await session.scalar(count(User.id, vip_clause)) or 0
    lifetime = await session.scalar(count(User.id, User.is_lifetime.is_(True))) or 0
    langs = dict((await session.execute(select(User.lang, func.count(User.id)).group_by(User.lang))).all())

    views = await session.scalar(count(ViewLog.id, *_since(ViewLog.created_at, start))) or 0
    viewers = await session.scalar(select(func.count(func.distinct(ViewLog.user_id))).where(*_since(ViewLog.created_at, start))) or 0
    top = (
        await session.execute(
            select(Movie.code, Movie.title_uz, func.count(ViewLog.id).label("n"))
            .join(Movie, Movie.id == ViewLog.movie_id).where(*_since(ViewLog.created_at, start))
            .group_by(Movie.code, Movie.title_uz).order_by(func.count(ViewLog.id).desc()).limit(5)
        )
    ).all()

    approved = [Payment.status == "approved", *_since(Payment.reviewed_at, start)]
    paid_n = await session.scalar(count(Payment.id, *approved)) or 0
    revenue = await session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(*approved)) or 0
    payers = await session.scalar(select(func.count(func.distinct(Payment.user_id))).where(*approved)) or 0
    per_plan = (
        await session.execute(
            select(Plan.name_uz, func.count(Payment.id), func.coalesce(func.sum(Payment.amount), 0))
            .join(Plan, Plan.id == Payment.plan_id).where(*approved).group_by(Plan.name_uz).order_by(func.sum(Payment.amount).desc())
        )
    ).all()
    waiting = await session.scalar(count(Payment.id, Payment.status == "waiting_review")) or 0
    rejected = await session.scalar(count(Payment.id, Payment.status == "rejected", *_since(Payment.reviewed_at, start))) or 0

    locked = await _locked_users(start)
    converted = 0
    if locked:
        converted = await session.scalar(
            select(func.count(func.distinct(Payment.user_id))).where(*approved, Payment.user_id.in_(locked))
        ) or 0

    sources = (
        await session.execute(
            select(User.source, func.count(User.id)).where(User.source.is_not(None), *_since(User.created_at, start))
            .group_by(User.source).order_by(func.count(User.id).desc()).limit(5)
        )
    ).all()
    refs, ref_days = (
        await session.execute(
            select(func.count(Referral.id), func.coalesce(func.sum(Referral.bonus_days), 0)).where(*_since(Referral.created_at, start))
        )
    ).one()
    ad_views = await session.scalar(count(AdView.id, *_since(AdView.created_at, start))) or 0
    ad_clicks = await session.scalar(count(AdClick.id, *_since(AdClick.created_at, start))) or 0

    lines = [
        f"📊 <b>Statistika</b> — {PERIODS[period]}",
        "",
        "👥 <b>Foydalanuvchilar</b>",
        f"• Jami: <b>{total}</b> • Yangi: <b>{new}</b> • Faol: <b>{active}</b>",
        f"• 💎 VIP hozir: <b>{vip_now}</b> (👑 umrbod: {lifetime})",
        f"• 🤖 Botni bloklagan: {blocked} • 🚫 Banlangan: {banned}",
        f"• 🌐 Til: 🇺🇿 {langs.get('uz', 0)} • 🇷🇺 {langs.get('ru', 0)} • tanlanmagan {langs.get(None, 0)}",
        "",
        "🎬 <b>Ko'rishlar</b>",
        f"• Jami: <b>{views}</b> • Noyob ko'ruvchilar: <b>{viewers}</b>",
    ]
    lines += [f"  {i}. {code} — {esc(title) or '—'}: {n}" for i, (code, title, n) in enumerate(top, 1)]
    lines += [
        "",
        "💰 <b>Daromad</b>",
        f"• Tasdiqlangan: <b>{paid_n}</b> ta • <b>{money(int(revenue))}</b> so'm • to'lagan odam: {payers}",
        f"• ⏳ Kutilmoqda: {waiting} • ❌ Rad etilgan: {rejected}",
    ]
    lines += [f"  • {esc(name)}: {n} ta — {money(int(s))} so'm" for name, n, s in per_plan]
    if locked:
        rate = f" ({converted / len(locked) * 100:.1f}%)" if locked else ""
        lines += [
            "",
            "🔒 <b>VIP-kino voronkasi</b>",
            f"• Qulfni ko'rganlar (noyob): <b>{len(locked)}</b> • ulardan VIP olganlar: <b>{converted}</b>{rate}",
        ]
    if sources:
        lines += ["", "📍 <b>Manbalar (yangi foydalanuvchilar)</b>"]
        lines += [f"  • {src}: {n}" for src, n in sources]
    lines += [
        "",
        f"🤝 Referallar: <b>{refs}</b> ta • {ref_days} kun bonus",
        f"📣 Reklama: 👁 {ad_views} • 👆 {ad_clicks}",
    ]

    if period in ("7d", "30d"):
        lines += ["", "📈 <b>Yangi foydalanuvchilar (oxirgi 7 kun)</b>"]
        lines += await _daily_new_users(session)
    return "\n".join(lines)


async def _daily_new_users(session: AsyncSession) -> list[str]:
    today = datetime.now(settings.tz).date()
    first = datetime.combine(today - timedelta(days=6), datetime.min.time(), tzinfo=settings.tz)
    local_day = func.date(func.timezone(settings.timezone, User.created_at))
    rows = dict(
        (
            await session.execute(
                select(local_day, func.count(User.id)).where(User.created_at >= first.astimezone(timezone.utc)).group_by(local_day)
            )
        ).all()
    )
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    peak = max([rows.get(d, 0) for d in days] + [1])
    return [f"<code>{d:%d.%m}</code> {'█' * round(rows.get(d, 0) / peak * 10) or '▏'} {rows.get(d, 0)}" for d in days]
