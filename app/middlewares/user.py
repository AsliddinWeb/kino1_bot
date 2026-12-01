from datetime import datetime, timedelta, timezone

from aiogram import BaseMiddleware
from aiogram.types import Update
from redis.asyncio import Redis

from app.db.models import User
from app.locales import DEFAULT_LANG, t
from app.middlewares.throttling import ADMIN_CACHE_KEY
from app.services.bans import get_active_ban
from app.services.roles import is_admin, is_superuser
from app.services.review import PAYMENT_CHAT_KEY, review_targets
from app.services.settings_store import get_setting, set_setting
from app.utils.start_payload import parse_start_payload
from app.utils.timefmt import fmt_dt

ACTIVE_TOUCH = timedelta(minutes=5)


class UserMiddleware(BaseMiddleware):
    """Foydalanuvchini yaratadi/yangilaydi, ban va texnik rejimni tekshiradi, kontekstni to'ldiradi."""

    def __init__(self, redis: Redis):
        self.redis = redis

    async def __call__(self, handler, event: Update, data):
        tg_user = data.get("event_from_user")
        # Kanal postlari va foydalanuvchisiz update'lar uchun
        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        session = data["session"]
        bot = data["bot"]
        now = datetime.now(timezone.utc)

        # Faqat bot bilan shaxsiy muloqot foydalanuvchi yaratadi va ban/texnik rejimga tushadi.
        # Guruh xabarlari (bot admin bo'lgan guruhda hammasi keladi), kanal zayavkalari, kanal a'zoligi
        # o'zgarishlari, cheklar guruhidagi tugmalar — foydalanuvchi yozuvini yaratmaydi.
        msg, call = event.message, event.callback_query
        private = (
            (msg is not None and msg.chat.type == "private")
            or (call is not None and (call.message is None or call.message.chat.type == "private"))
            or (event.my_chat_member is not None and event.my_chat_member.chat.type == "private")
        )
        if not private:
            if msg is not None:
                # Oddiy guruh supergroupga aylansa Telegram yangi ID beradi — cheklar guruhini kuzatib boramiz
                if msg.migrate_to_chat_id and await review_targets(session) == [msg.chat.id]:
                    await set_setting(session, PAYMENT_CHAT_KEY, str(msg.migrate_to_chat_id))
                return await handler(event, data)  # guruh xabari: routerlar baribir faqat shaxsiy chatni qabul qiladi
            admin = await is_admin(session, tg_user.id)
            data.update(lang=DEFAULT_LANG, is_admin=admin, is_superuser=is_superuser(tg_user.id))
            return await handler(event, data)

        user = await session.get(User, tg_user.id)
        if user is None:
            source = referrer_id = None
            if event.message and event.message.text and event.message.text.startswith("/start"):
                payload = parse_start_payload(event.message.text)
                source = payload.source
                if payload.referrer_id and payload.referrer_id != tg_user.id:
                    if await session.get(User, payload.referrer_id):
                        referrer_id = payload.referrer_id
            user = User(
                id=tg_user.id,
                username=tg_user.username,
                full_name=tg_user.full_name,
                source=source,
                referrer_id=referrer_id,
            )
            session.add(user)
            await session.flush()
        else:
            if user.username != tg_user.username:
                user.username = tg_user.username
            if user.full_name != tg_user.full_name:
                user.full_name = tg_user.full_name
            if user.is_blocked and event.my_chat_member is None:
                user.is_blocked = False  # yozyapti — demak botni blokdan chiqargan
            if now - user.last_active > ACTIVE_TOUCH:
                user.last_active = now

        admin = await is_admin(session, user.id)
        lang = user.lang or DEFAULT_LANG
        data.update(user=user, lang=lang, is_admin=admin, is_superuser=is_superuser(user.id))

        if admin:
            await self.redis.set(ADMIN_CACHE_KEY.format(user.id), "1", ex=600)  # throttling adminni tanisin
            return await handler(event, data)
        if msg is None and call is None:
            return await handler(event, data)  # masalan, botni bloklash/blokdan chiqarish — ban/texnik rejimsiz

        # --- Ban ---
        ban = await get_active_ban(session, user.id)
        if ban:
            if await self.redis.set(f"ban_notice:{user.id}", "1", ex=3600, nx=True):
                until = fmt_dt(ban.expires_at) or t(lang, "ban_forever")
                reason = ban.reason or t(lang, "ban_no_reason")
                await bot.send_message(user.id, t(lang, "banned", reason=reason, until=until))
            if event.callback_query:
                await event.callback_query.answer()
            return None

        # --- Texnik rejim ---
        if await get_setting(session, "maintenance") == "1":
            if await self.redis.set(f"maint_notice:{user.id}", "1", ex=300, nx=True):
                await bot.send_message(user.id, t(lang, "maintenance"))
            if event.callback_query:
                await event.callback_query.answer()
            return None

        return await handler(event, data)
