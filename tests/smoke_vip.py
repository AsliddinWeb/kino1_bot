"""4-bosqich smoke-testi: tariflar, kartalar, to'lov, chek, tasdiqlash/rad etish, VIP muddati.

    docker compose run --rm --no-deps -e PAYMENT_ADMIN_CHAT_ID=-1009990000001 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_vip
"""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db.models import Card, Payment, Plan, User
from app.db.session import session_factory
from app.main import build_dispatcher
from app.services.seed import seed_defaults
from tests.smoke import SENT, FakeSession, cb_update, document_update, msg_update, photo_update

GROUP = settings.payment_admin_chat_id


def names():
    return [n for n, _ in SENT]


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


async def main():
    assert GROUP, "PAYMENT_ADMIN_CHAT_ID berilmagan"
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())
    admin = next(iter(settings.superusers))
    u1, u2 = 666000001, 666000002

    async def feed(update, label):
        SENT.clear()
        await dp.feed_update(bot, update)
        print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:36]) for n, d in SENT]}")

    async def db_get(model, *where):
        async with session_factory() as s:
            return await s.scalar(select(model).where(*where))

    async with session_factory() as s:
        await s.execute(delete(Payment))
        await s.execute(delete(Plan))
        await s.execute(delete(Card))
        await s.execute(delete(User).where(User.id.in_([u1, u2])))
        await s.commit()
    await seed_defaults()
    async with session_factory() as s:
        plans = {p.name_uz: p for p in (await s.scalars(select(Plan))).all()}
    assert len(plans) == 5 and plans["Oylik"].price == 39000, plans

    await feed(msg_update(u1, "/start"), "u1 start")
    await feed(cb_update(u1, "lang:uz"), "u1 til uz")

    # ---- kartasiz: to'lov boshlab bo'lmaydi
    await feed(msg_update(u1, "💎 VIP obuna"), "VIP menyu (kartasiz)")
    await feed(cb_update(u1, f"pl:{plans['Oylik'].id}"), "tarif tanladi (karta yo'q)")
    assert any("kartalari kiritilmagan" in x for x in texts()), SENT

    # ---- ADMIN: kartalar
    await feed(msg_update(admin, "💳 Kartalar"), "admin kartalar")
    await feed(msg_update(admin, "➕ Karta qo'shish"), "karta qo'shish")
    await feed(msg_update(admin, "Humo"), "bank")
    await feed(msg_update(admin, "98"), "karta raqami noto'g'ri")
    assert any("noto'g'ri" in x for x in texts())
    await feed(msg_update(admin, "9860123456789012"), "karta raqami")
    await feed(msg_update(admin, "Ali Valiyev"), "egasi")
    await feed(msg_update(admin, "➕ Karta qo'shish"), "karta 2")
    await feed(msg_update(admin, "Uzcard"), "bank")
    await feed(msg_update(admin, "8600 1111 2222 3333"), "raqam")
    await feed(msg_update(admin, "Vali Aliyev"), "egasi")
    cards = None
    async with session_factory() as s:
        cards = list((await s.scalars(select(Card).order_by(Card.id))).all())
    assert [c.number for c in cards] == ["9860 1234 5678 9012", "8600 1111 2222 3333"], cards

    # ---- ADMIN: tarif qo'shish / tahrirlash
    await feed(msg_update(admin, "💎 Tariflar"), "admin tariflar")
    await feed(msg_update(admin, "➕ Tarif qo'shish"), "tarif qo'shish")
    for txt in ("Test", "Тест", "3", "10 000"):
        await feed(msg_update(admin, txt), f"tarif: {txt}")
    test_plan = await db_get(Plan, Plan.name_uz == "Test")
    assert test_plan and test_plan.days == 3 and test_plan.price == 10000, test_plan
    await feed(cb_update(admin, f"ape:{test_plan.id}:price"), "narxni o'zgartirish")
    await feed(msg_update(admin, "12 000"), "yangi narx")
    assert (await db_get(Plan, Plan.id == test_plan.id)).price == 12000
    await feed(cb_update(admin, f"apx:{test_plan.id}"), "tarifni to'xtatish")
    assert (await db_get(Plan, Plan.id == test_plan.id)).is_active is False

    # ---- FOYDALANUVCHI: tariflar ro'yxati (to'xtatilgani ko'rinmaydi)
    await feed(msg_update(u1, "💎 VIP obuna"), "VIP menyu")
    kb = [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["inline_keyboard"]
    plan_rows = [r for r in kb if r[0]["callback_data"].startswith("pl:")]
    assert len(plan_rows) == 5, f"5 ta faol tarif bo'lishi kerak, {len(plan_rows)} ta"
    assert kb[-1][0]["callback_data"] == "promo:enter", "promo-kod tugmasi yo'q"

    # ---- to'lov boshlash
    monthly = plans["Oylik"]
    await feed(cb_update(u1, f"pl:{monthly.id}"), "Oylik tarif tanlandi")
    text = " ".join(texts())
    assert "9860 1234 5678 9012" in text and "8600 1111 2222 3333" in text and "39 000" in text, text
    pay1 = await db_get(Payment, Payment.user_id == u1)
    assert pay1.status == "created" and pay1.amount == 39000, pay1

    # noto'g'ri fayl
    await feed(document_update(u1, "text/plain"), "noto'g'ri fayl turi")
    assert any("rasm" in x for x in texts()), SENT
    # chek (rasm)
    await feed(photo_update(u1), "chek yuborildi")
    review = [(n, d) for n, d in SENT if n == "SendPhoto"]
    assert review and review[0][1]["chat_id"] == GROUP, SENT
    assert "pa:" in str(review[0][1]["reply_markup"]) and "pr:" in str(review[0][1]["reply_markup"])
    assert (await db_get(Payment, Payment.id == pay1.id)).status == "waiting_review"

    await feed(msg_update(u1, "💎 VIP obuna"), "VIP menyu (tekshiruvda)")
    assert any("tekshirilmoqda" in x for x in texts()), SENT

    # ---- ruxsatsiz odam bosadi
    await feed(cb_update(u2, f"pa:{pay1.id}"), "ruxsatsiz: tasdiqlash tugmasi")
    assert any(n == "AnswerCallbackQuery" and d.get("show_alert") for n, d in SENT), SENT
    assert (await db_get(Payment, Payment.id == pay1.id)).status == "waiting_review"

    # ---- admin tasdiqlaydi
    await feed(cb_update(admin, f"pa:{pay1.id}"), "ADMIN: tasdiqladi")
    user1 = await db_get(User, User.id == u1)
    now = datetime.now(timezone.utc)
    assert user1.vip_until and timedelta(days=29, hours=23) < user1.vip_until - now < timedelta(days=30, minutes=1), user1.vip_until
    assert any(n == "SendMessage" and d["chat_id"] == u1 and "VIP faollashtirildi" in d["text"] for n, d in SENT), SENT
    assert "EditMessageCaption" in names(), "guruhdagi xabar yangilanmadi"
    first_until = user1.vip_until

    # ---- ikkinchi admin bosadi: ikki marta VIP berilmaydi
    await feed(cb_update(admin, f"pa:{pay1.id}"), "ikkinchi bosish")
    assert any(n == "AnswerCallbackQuery" and "allaqachon" in d.get("text", "") for n, d in SENT), SENT
    assert (await db_get(User, User.id == u1)).vip_until == first_until

    # ---- VIP faol: haftalik xarid ustiga qo'shiladi
    weekly = plans["Haftalik"]
    await feed(msg_update(u1, "💎 VIP obuna"), "VIP menyu (faol)")
    assert any("VIP faol" in x for x in texts()), SENT
    await feed(cb_update(u1, f"pl:{weekly.id}"), "Haftalik tanladi")
    await feed(photo_update(u1), "chek 2")
    pay2 = await db_get(Payment, Payment.user_id == u1, Payment.plan_id == weekly.id)
    await feed(cb_update(admin, f"pa:{pay2.id}"), "ADMIN: tasdiqladi 2")
    extended = (await db_get(User, User.id == u1)).vip_until
    assert abs((extended - first_until) - timedelta(days=7)) < timedelta(seconds=5), (first_until, extended)

    # ---- rad etish
    daily = plans["Kunlik"]
    await feed(cb_update(u1, f"pl:{daily.id}"), "Kunlik tanladi")
    await feed(photo_update(u1), "chek 3")
    pay3 = await db_get(Payment, Payment.user_id == u1, Payment.plan_id == daily.id)
    await feed(cb_update(admin, f"pr:{pay3.id}"), "ADMIN: rad etish menyusi")
    assert "EditMessageReplyMarkup" in names()
    await feed(cb_update(admin, f"prr:{pay3.id}:3"), "ADMIN: sabab 3")
    rejected = await db_get(Payment, Payment.id == pay3.id)
    assert rejected.status == "rejected" and rejected.reject_reason == "To'lov tushmadi", rejected
    assert any(n == "SendMessage" and d["chat_id"] == u1 and "tasdiqlanmadi" in d["text"] and "hisobimizga" in d["text"] for n, d in SENT), SENT
    await feed(cb_update(admin, f"pa:{pay3.id}"), "rad etilganni tasdiqlash urinishi")
    assert (await db_get(Payment, Payment.id == pay3.id)).status == "rejected"
    assert (await db_get(User, User.id == u1)).vip_until == extended, "rad etilganga VIP berildi!"

    # ---- umrbod
    life = plans["Umrbod"]
    await feed(cb_update(u1, f"pl:{life.id}"), "Umrbod tanladi")
    await feed(photo_update(u1), "chek 4")
    pay4 = await db_get(Payment, Payment.user_id == u1, Payment.plan_id == life.id)
    await feed(cb_update(admin, f"pa:{pay4.id}"), "ADMIN: umrbod tasdiqladi")
    assert (await db_get(User, User.id == u1)).is_lifetime is True
    assert any("Umrbod" in x for x in texts()), SENT
    await feed(msg_update(u1, "💎 VIP obuna"), "umrbod: VIP menyu")
    assert any("umrbod VIP" in x for x in texts()), SENT

    # ---- bekor qilish
    await feed(msg_update(u2, "/start"), "u2 start")
    await feed(cb_update(u2, "lang:ru"), "u2 til ru")
    await feed(cb_update(u2, f"pl:{monthly.id}"), "u2 tarif (ru)")
    assert any("Оплата" in x for x in texts()), SENT
    pay5 = await db_get(Payment, Payment.user_id == u2)
    await feed(cb_update(u2, f"pc:{pay5.id}"), "u2 bekor qildi")
    assert (await db_get(Payment, Payment.id == pay5.id)).status == "cancelled"
    await feed(photo_update(u2), "bekor qilingandan keyin rasm")
    assert "SendPhoto" not in names(), "bekor qilingan to'lovga chek ketdi"

    # ---- to'lovlar bo'limi
    await feed(msg_update(admin, "🧾 To'lovlar"), "admin: to'lovlar")
    await feed(msg_update(admin, "📜 To'lovlar tarixi"), "tarix")
    assert any("Oxirgi to'lovlar" in x for x in texts()), SENT

    async with session_factory() as s:
        await s.execute(delete(Payment))
        await s.execute(delete(Card))
        await s.execute(delete(User).where(User.id.in_([u1, u2])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
