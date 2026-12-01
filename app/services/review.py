"""To'lov cheklarini adminlarga yuborish va qaror bo'yicha barcha xabarlarni yangilash."""
import html
import json
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Payment, Plan, User
from app.redis_client import get_redis
from app.services.payments import REJECT_REASONS
from app.services.settings_store import get_setting
from app.services.vip import money
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

log = logging.getLogger("kinobot.review")
REVIEW_TTL = 30 * 24 * 3600


def review_kb(payment_id: int) -> Markup:
    return Markup(
        inline_keyboard=[
            [
                Btn(text="✅ Tasdiqlash", callback_data=f"pa:{payment_id}"),
                Btn(text="❌ Rad etish", callback_data=f"pr:{payment_id}"),
            ]
        ]
    )


def reasons_kb(payment_id: int) -> Markup:
    rows = [[Btn(text=label, callback_data=f"prr:{payment_id}:{k}")] for k, label in REJECT_REASONS.items()]
    rows.append([Btn(text="🔙 Orqaga", callback_data=f"pb:{payment_id}")])
    return Markup(inline_keyboard=rows)


def admin_label(tg_user) -> str:
    return f"@{tg_user.username}" if tg_user.username else html.escape(tg_user.full_name)


def review_caption(payment: Payment, user: User, plan: Plan, status_line: str = "⏳ Tekshirilmoqda") -> str:
    name = html.escape(user.full_name or str(user.id))
    username = f" (@{user.username})" if user.username else ""
    return (
        f"🧾 <b>To'lov #{payment.id}</b>\n"
        f"👤 <a href=\"tg://user?id={user.id}\">{name}</a>{username}\n"
        f"🆔 <code>{user.id}</code>\n"
        f"📦 Tarif: {plan.emoji} {esc(plan.name_uz)}\n"
        f"💰 Summa: <b>{money(payment.amount)}</b> so'm\n"
        f"🕒 {fmt_dt(payment.submitted_at) or '—'}\n\n"
        f"{status_line}"
    )


PAYMENT_CHAT_KEY = "payment_chat_id"   # sozlama: guruh ID si; "0" — superuserlarning shaxsiy chati


async def review_targets(session: AsyncSession) -> list[int]:
    """Cheklar qayerga tushadi: admin panelda tanlangan guruh, bo'lmasa .env dagi PAYMENT_ADMIN_CHAT_ID,
    u ham bo'lmasa superuserlarning shaxsiy chatlari."""
    raw = await get_setting(session, PAYMENT_CHAT_KEY, "")
    if raw == "0":
        return sorted(settings.superusers)
    if raw.lstrip("-").isdigit():
        return [int(raw)]
    return [settings.payment_admin_chat_id] if settings.payment_admin_chat_id else sorted(settings.superusers)


async def _remember(payment_id: int, chat_id: int, message_id: int) -> None:
    redis = get_redis()
    key = f"pay_msgs:{payment_id}"
    raw = await redis.get(key)
    items = json.loads(raw) if raw else []
    items.append([chat_id, message_id])
    await redis.set(key, json.dumps(items), ex=REVIEW_TTL)


async def send_for_review(bot: Bot, payment: Payment, user: User, plan: Plan, targets: list[int]) -> int:
    """Chekni nishonlarga yuboradi. Muvaffaqiyatli yuborilganlar sonini qaytaradi."""
    caption = review_caption(payment, user, plan)
    ok = 0
    for chat_id in targets:
        try:
            if payment.receipt_type == "document":
                msg = await bot.send_document(chat_id, payment.receipt_file_id, caption=caption, reply_markup=review_kb(payment.id))
            else:
                msg = await bot.send_photo(chat_id, payment.receipt_file_id, caption=caption, reply_markup=review_kb(payment.id))
        except TelegramAPIError as e:
            log.error("Chek %s ga yuborilmadi: %s", chat_id, e)
            continue
        ok += 1
        await _remember(payment.id, chat_id, msg.message_id)
        if payment.review_message_id is None:
            payment.review_chat_id, payment.review_message_id = chat_id, msg.message_id
    return ok


async def _edit_all(bot: Bot, payment_id: int, caption: str, markup: Markup | None) -> None:
    raw = await get_redis().get(f"pay_msgs:{payment_id}")
    for chat_id, message_id in json.loads(raw) if raw else []:
        try:
            await bot.edit_message_caption(chat_id=chat_id, message_id=message_id, caption=caption, reply_markup=markup)
        except TelegramAPIError:
            pass  # xabar o'chirilgan yoki o'zgarmagan bo'lishi mumkin


async def finalize_review(bot: Bot, payment: Payment, user: User, plan: Plan, status_line: str) -> None:
    """Qaror qabul qilingach barcha adminlardagi xabarni yangilaydi va tugmalarni olib tashlaydi."""
    await _edit_all(bot, payment.id, review_caption(payment, user, plan, status_line), None)
