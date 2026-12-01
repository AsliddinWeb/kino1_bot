"""Global xato ishlovchi testi: foydalanuvchiga umumiy javob, superuserga xabar (takrorlanmaydi), zararsiz xatolar jimgina.

    docker compose run --rm --no-deps -e THROTTLE_LIMIT=1000 -v "$PWD/tests:/app/tests" bot python -m tests.smoke_errors
"""
import asyncio

from aiogram import Bot, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from redis.asyncio import Redis
from sqlalchemy import delete

from app.config import settings
from app.db.models import User
from app.db.session import session_factory
from app.main import build_dispatcher
from tests.smoke import SENT, FakeSession, cb_update, msg_update

SUPER = next(iter(settings.superusers))
USER = 777000111


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    # Sinov uchun xato beradigan handlerlar (root routerdan OLDIN turishi kerak)
    probe = Router(name="probe")

    @probe.message(Command("boom"))
    async def boom(message):  # noqa: ANN001
        raise RuntimeError("sinov xatosi <b>&</b>")  # HTML belgilari ham xavfsiz yuborilishi kerak

    @probe.message(Command("blocked"))
    async def blocked(message):  # noqa: ANN001
        raise TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user")

    @probe.message(Command("notmod"))
    async def notmod(message):  # noqa: ANN001
        raise TelegramBadRequest(method=None, message="Bad Request: message is not modified")

    @probe.callback_query(lambda c: c.data == "cb_boom")
    async def cb_boom(call):  # noqa: ANN001
        raise ValueError("callback xatosi")

    dp.include_router(probe)
    dp.sub_routers.insert(0, dp.sub_routers.pop())

    async with session_factory() as s:
        await s.execute(delete(User).where(User.id == USER))
        s.add(User(id=USER, full_name="Probe", lang="ru"))
        await s.commit()

    async def feed(update, label):
        SENT.clear()
        await dp.feed_update(bot, update)
        print(f"✅ {label}: {[(n, (d.get('text') or '')[:40]) for n, d in SENT]}")

    # 1) oddiy xato: foydalanuvchi (ruscha) umumiy javob oladi, superuserga xabar boradi
    await feed(msg_update(USER, "/boom"), "xato → foydalanuvchi va superuser")
    to_user = [d for n, d in SENT if n == "SendMessage" and d["chat_id"] == USER]
    to_super = [d for n, d in SENT if n == "SendMessage" and d["chat_id"] == SUPER]
    assert to_user and "Произошла ошибка" in to_user[0]["text"], SENT
    assert to_super and "Bot xatosi" in to_super[0]["text"] and "RuntimeError" in to_super[0]["text"], SENT
    assert "&lt;b&gt;" in to_super[0]["text"], "xato matni HTML dan tozalanmagan"
    assert str(USER) in to_super[0]["text"]

    # 2) xuddi shu xato qayta: foydalanuvchiga javob bor, superuserga takror xabar yo'q
    await feed(msg_update(USER, "/boom"), "takror xato → superuserga qayta yuborilmaydi")
    assert any(d["chat_id"] == USER for n, d in SENT if n == "SendMessage")
    assert not any(d["chat_id"] == SUPER for n, d in SENT if n == "SendMessage"), "takroriy xato spam qildi"

    # 3) boshqa turdagi xato — yana xabar
    await feed(cb_update(USER, "cb_boom"), "callback xatosi")
    assert any(n == "AnswerCallbackQuery" and d.get("show_alert") for n, d in SENT), SENT
    assert any(d["chat_id"] == SUPER and "ValueError" in d["text"] for n, d in SENT if n == "SendMessage"), SENT

    # 4) zararsiz xatolar: hech kimga xabar yo'q
    await feed(msg_update(USER, "/blocked"), "foydalanuvchi botni bloklagan → jim")
    assert not [1 for n, d in SENT if n == "SendMessage"], SENT
    await feed(msg_update(USER, "/notmod"), "'message is not modified' → jim")
    assert not [1 for n, d in SENT if n == "SendMessage"], SENT

    # 5) xato keyingi update'larni to'xtatmaydi
    await feed(msg_update(USER, "salom"), "xatodan keyin bot ishlayveradi")
    assert any(n == "SendMessage" for n, _ in SENT)

    async with session_factory() as s:
        await s.execute(delete(User).where(User.id == USER))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
