"""CSV eksport (Excel/Google Sheets'da to'g'ri ochiladi)."""
import csv
import io
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Movie, Payment, Plan, User
from app.utils.timefmt import fmt_dt

EXPORTS = {"users": "👥 Foydalanuvchilar", "payments": "💳 To'lovlar", "movies": "🎬 Kinolar"}


def safe(value) -> str:
    """CSV orqali formula kiritish (=, +, -, @) hujumidan himoya: xavfli qiymat oldiga ' qo'yiladi."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return fmt_dt(value) or ""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv(header: list[str], rows) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe(c) for c in row])
    return buf.getvalue().encode("utf-8-sig")  # BOM: Excel UTF-8 ni to'g'ri taniydi


async def build(session: AsyncSession, kind: str) -> tuple[str, bytes]:
    if kind == "users":
        users = (await session.scalars(select(User).order_by(User.created_at))).all()
        return "users.csv", _csv(
            ["id", "username", "full_name", "lang", "vip_until", "is_lifetime", "is_blocked", "source", "referrer_id", "created_at", "last_active"],
            ([u.id, u.username, u.full_name, u.lang, u.vip_until, u.is_lifetime, u.is_blocked, u.source, u.referrer_id, u.created_at, u.last_active] for u in users),
        )
    if kind == "payments":
        rows = (
            await session.execute(
                select(Payment, Plan.name_uz).join(Plan, Plan.id == Payment.plan_id).order_by(Payment.id)
            )
        ).all()
        return "payments.csv", _csv(
            ["id", "user_id", "plan", "original_amount", "amount", "promo_id", "status", "created_at", "reviewed_at", "reviewed_by", "reject_reason"],
            ([p.id, p.user_id, plan, p.original_amount, p.amount, p.promo_id, p.status, p.created_at, p.reviewed_at, p.reviewed_by, p.reject_reason] for p, plan in rows),
        )
    movies = (await session.scalars(select(Movie).order_by(Movie.code))).all()
    return "movies.csv", _csv(
        ["code", "type", "title_uz", "title_ru", "year", "genres", "vip_only", "is_active", "views", "created_at"],
        ([m.code, m.type, m.title_uz, m.title_ru, m.year, m.genres, m.vip_only, m.is_active, m.views, m.created_at] for m in movies),
    )
