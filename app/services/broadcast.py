"""Ommaviy xabar yuborish (broadcast): segmentlar, tezlik cheklovi, to'xtatish, natija."""
import asyncio
import logging
import time
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Ban, Broadcast, User
from app.db.session import session_factory

log = logging.getLogger("kinobot.broadcast")

SEGMENTS = {
    "all": "👥 Hammasi", "vip": "💎 VIP", "non_vip": "🆓 VIP bo'lmaganlar", "uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Ruscha",
}
SEND_PAUSE = 0.05          # ~20 xabar/s (Telegram chegarasi ~30/s)
PROGRESS_EVERY = 4.0       # progress xabarini yangilash oralig'i (soniya)
RUNNING: dict[int, asyncio.Task] = {}


def _segment_filters(segment: str) -> list:
    now = datetime.now(timezone.utc)
    vip = or_(User.is_lifetime.is_(True), User.vip_until > now)
    # `~vip` ishlatilmaydi: vip_until NULL bo'lsa, NOT(NULL) ham NULL bo'lib, foydalanuvchi tushib qolardi
    non_vip = and_(User.is_lifetime.is_(False), or_(User.vip_until.is_(None), User.vip_until <= now))
    banned = select(Ban.user_id).where(Ban.is_active.is_(True), or_(Ban.expires_at.is_(None), Ban.expires_at > now))
    filters = [User.is_blocked.is_(False), User.id.not_in(banned)]
    if segment == "vip":
        filters.append(vip)
    elif segment == "non_vip":
        filters.append(non_vip)
    elif segment in ("uz", "ru"):
        filters.append(User.lang == segment)
    return filters


async def count_segment(session: AsyncSession, segment: str) -> int:
    return await session.scalar(select(func.count(User.id)).where(*_segment_filters(segment))) or 0


async def recipients(session: AsyncSession, segment: str) -> list[int]:
    return list((await session.scalars(select(User.id).where(*_segment_filters(segment)).order_by(User.id))).all())


def stop_kb(broadcast_id: int) -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🛑 To'xtatish", callback_data=f"bcstop:{broadcast_id}")]])


async def recover_interrupted() -> int:
    """Bot qayta ishga tushganda yarim yo'lda qolgan broadcastlarni 'bekor qilingan' deb belgilaydi."""
    async with session_factory() as session:
        res = await session.execute(
            update(Broadcast).where(Broadcast.status.in_(("running", "pending"))).values(status="cancelled").returning(Broadcast.id)
        )
        await session.commit()
        return len(res.all())


async def _send_one(bot: Bot, uid: int, src_chat: int, src_msg: int, markup: Markup | None) -> str:
    """'ok' | 'blocked' | 'failed'. Telegram kutishni so'rasa (flood) kutib qayta uriniladi."""
    for _ in range(3):
        try:
            await bot.copy_message(uid, src_chat, src_msg, reply_markup=markup)
            return "ok"
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            return "blocked"
        except TelegramBadRequest as e:
            msg = str(e).lower()
            return "blocked" if ("chat not found" in msg or "deactivated" in msg) else "failed"
        except TelegramAPIError as e:
            log.warning("Broadcast xatosi (%s): %s", uid, e)
            return "failed"
    return "failed"


async def _is_cancelled(broadcast_id: int) -> bool:
    async with session_factory() as session:
        return await session.scalar(select(Broadcast.status).where(Broadcast.id == broadcast_id)) == "cancelled"


async def _save(broadcast_id: int, sent: int, failed: int, blocked: list[int], **extra) -> None:
    async with session_factory() as session:
        await session.execute(update(Broadcast).where(Broadcast.id == broadcast_id).values(sent=sent, failed=failed, **extra))
        if blocked:
            await session.execute(update(User).where(User.id.in_(blocked)).values(is_blocked=True))
        await session.commit()


def _progress_text(bc_id: int, segment: str, done: int, total: int, sent: int, failed: int) -> str:
    pct = int(done / total * 100) if total else 100
    return (
        f"📨 <b>Xabar yuborilmoqda</b> (#{bc_id})\n🎯 {SEGMENTS[segment]}\n\n"
        f"⏳ {done}/{total} ({pct}%)\n✅ Yuborildi: {sent}\n❌ Xato: {failed}"
    )


async def run(bot: Bot, broadcast_id: int, buttons: list[dict] | None, admin_chat: int, progress_msg: int | None) -> None:
    async with session_factory() as session:
        bc = await session.get(Broadcast, broadcast_id)
        ids = await recipients(session, bc.segment)
        bc.total, bc.status = len(ids), "running"
        src_chat, src_msg, segment, total = bc.source_chat_id, bc.source_message_id, bc.segment, len(ids)
        await session.commit()
    markup = Markup(inline_keyboard=[[Btn(text=b["text"], url=b["url"])] for b in buttons]) if buttons else None

    sent = failed = 0
    blocked: list[int] = []
    cancelled = False
    last_edit = 0.0
    for i, uid in enumerate(ids):
        if i % 20 == 0 and await _is_cancelled(broadcast_id):
            cancelled = True
            break
        result = await _send_one(bot, uid, src_chat, src_msg, markup)
        if result == "ok":
            sent += 1
        else:
            failed += 1
            if result == "blocked":
                blocked.append(uid)
        await asyncio.sleep(SEND_PAUSE)
        if (i + 1) % 25 == 0:
            await _save(broadcast_id, sent, failed, blocked)
            blocked = []
            if progress_msg and time.monotonic() - last_edit > PROGRESS_EVERY:
                last_edit = time.monotonic()
                try:
                    await bot.edit_message_text(
                        _progress_text(broadcast_id, segment, i + 1, total, sent, failed),
                        chat_id=admin_chat, message_id=progress_msg, reply_markup=stop_kb(broadcast_id),
                    )
                except TelegramAPIError:
                    pass

    await _save(
        broadcast_id, sent, failed, blocked,
        status="cancelled" if cancelled else "done", finished_at=datetime.now(timezone.utc),
    )
    title = "🛑 <b>Xabar to'xtatildi</b>" if cancelled else "✅ <b>Xabar yuborildi</b>"
    summary = f"{title} (#{broadcast_id})\n🎯 {SEGMENTS[segment]}\n\n✅ Yetkazildi: <b>{sent}</b>\n❌ Xato/bloklagan: <b>{failed}</b>\n👥 Jami: {total}"
    try:
        if progress_msg:
            await bot.edit_message_text(summary, chat_id=admin_chat, message_id=progress_msg)
        else:
            await bot.send_message(admin_chat, summary)
    except TelegramAPIError:
        pass


def start(bot: Bot, broadcast_id: int, buttons: list[dict] | None, admin_chat: int, progress_msg: int | None) -> None:
    task = asyncio.create_task(run(bot, broadcast_id, buttons, admin_chat, progress_msg))
    RUNNING[broadcast_id] = task

    def _done(t: asyncio.Task) -> None:
        RUNNING.pop(broadcast_id, None)
        if not t.cancelled() and t.exception():
            log.error("Broadcast #%s yiqildi: %r", broadcast_id, t.exception())

    task.add_done_callback(_done)
