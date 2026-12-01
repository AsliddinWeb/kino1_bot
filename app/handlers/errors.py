"""Global xato ishlovchi: xatoni logga yozadi, foydalanuvchiga muloyim javob beradi, superuserga xabar yuboradi."""
import hashlib
import html
import logging
import traceback

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.types import ErrorEvent

from app.config import settings
from app.locales import t
from app.redis_client import get_redis

log = logging.getLogger("kinobot.errors")
router = Router(name="errors")

NOTICE_SECONDS = 600   # bir xil xato haqida superuserga 10 daqiqada 1 marta xabar
QUIET = ("message is not modified", "query is too old", "message to edit not found", "message can't be deleted")


def _actor_id(event: ErrorEvent) -> int | None:
    update = event.update
    for part in (update.message, update.callback_query, update.chat_join_request, update.my_chat_member):
        if part is not None and getattr(part, "from_user", None):
            return part.from_user.id
    return None


async def _notice_text(event: ErrorEvent) -> str | None:
    """Superuserga yuboriladigan matn; shu xato yaqinda yuborilgan bo'lsa None."""
    exc = event.exception
    tb = "".join(traceback.format_exception(exc))
    signature = hashlib.sha1(f"{type(exc).__name__}|{'|'.join(tb.strip().splitlines()[-3:])}".encode()).hexdigest()[:12]
    try:
        if not await get_redis().set(f"err:{signature}", "1", ex=NOTICE_SECONDS, nx=True):
            return None
    except Exception:  # noqa: BLE001 — Redis ishlamasa ham xabar yuboramiz
        pass
    return (
        "🚨 <b>Bot xatosi</b>\n"
        f"<code>{html.escape(type(exc).__name__)}</code>: {html.escape(str(exc)[:300])}\n"
        f"👤 Foydalanuvchi: <code>{_actor_id(event)}</code> • update: {event.update.event_type}\n\n"
        f"<pre>{html.escape(tb[-1200:])}</pre>"
    )


@router.errors()
async def on_error(event: ErrorEvent, bot: Bot, lang: str = "uz") -> bool:
    exc = event.exception

    # Zararsiz, kutilgan holatlar
    if isinstance(exc, TelegramForbiddenError):
        return True  # foydalanuvchi botni bloklagan
    if isinstance(exc, TelegramBadRequest) and any(q in str(exc).lower() for q in QUIET):
        return True

    log.error("Update #%s ishlovida xato", event.update.update_id, exc_info=exc)
    update = event.update

    # Foydalanuvchiga umumiy javob
    try:
        if update.message:
            await bot.send_message(update.message.chat.id, t(lang, "error"))
        elif update.callback_query:
            await update.callback_query.answer(t(lang, "error"), show_alert=True)
    except TelegramAPIError:
        pass

    # Superuserga xabar
    try:
        text = await _notice_text(event)
        if text:
            for admin_id in settings.superusers:
                try:
                    await bot.send_message(admin_id, text)
                except TelegramAPIError:
                    pass
    except Exception:  # noqa: BLE001 — xabar berishdagi xato asosiy ishlovni buzmasin
        log.exception("Superuserga xato xabarini yuborib bo'lmadi")
    return True
