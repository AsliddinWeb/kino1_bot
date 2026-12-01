"""Spam uchun avtomatik ban testi (THROTTLE_LIMIT kichik bo'lishi kerak).

    docker compose run --rm --no-deps -e THROTTLE_LIMIT=3 -v "$PWD/tests:/app/tests" bot python -m tests.smoke_spam
"""
import asyncio

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db.models import Ban, User
from app.db.session import session_factory
from app.main import build_dispatcher
from tests.smoke import SENT, FakeSession, msg_update

SUPER = next(iter(settings.superusers))
SPAMMER = 222000001


async def main():
    assert settings.throttle_limit <= 5, "THROTTLE_LIMIT kichik bo'lishi kerak (masalan 3)"
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    async with session_factory() as s:
        await s.execute(delete(Ban).where(Ban.user_id.in_([SPAMMER, SUPER])))
        await s.execute(delete(User).where(User.id.in_([SPAMMER, SUPER])))
        s.add(User(id=SPAMMER, full_name="Spammer", lang="uz"))
        await s.commit()

    answered = 0
    for i in range(80):
        SENT.clear()
        await dp.feed_update(bot, msg_update(SPAMMER, f"spam {i}"))
        answered += len([1 for n, _ in SENT if n == "SendMessage"])
    print(f"✅ 80 ta xabardan {answered} tasiga javob berildi (qolganlari tashlandi)")
    assert answered < 20, answered

    async with session_factory() as s:
        ban = await s.scalar(select(Ban).where(Ban.user_id == SPAMMER, Ban.is_active.is_(True)))
    assert ban and ban.banned_by is None and "Spam" in (ban.reason or ""), ban
    assert ban.expires_at is not None, "avtomatik ban muddatli bo'lishi kerak"
    print(f"✅ spammer avtomatik banlandi: {ban.reason}, muddati {ban.expires_at:%H:%M}")

    # superuser spam qilsa ham banlanmaydi
    for i in range(80):
        await dp.feed_update(bot, msg_update(SUPER, f"admin spam {i}"))
    async with session_factory() as s:
        assert await s.scalar(select(Ban).where(Ban.user_id == SUPER)) is None
    print("✅ superuser banlanmadi")

    async with session_factory() as s:
        await s.execute(delete(Ban).where(Ban.user_id.in_([SPAMMER, SUPER])))
        await s.execute(delete(User).where(User.id.in_([SPAMMER, SUPER])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
