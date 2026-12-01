"""5-bosqich smoke-testi: to'lov eslatmalari, VIP tugash ogohlantirishlari, admin eslatmalari.

    docker compose run --rm --no-deps -e PAYMENT_ADMIN_CHAT_ID=-1009990000001 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_reminders
"""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, func, select, update

from app.config import settings
from app.db.models import Card, Payment, PaymentReminder, Plan, User
from app.db.session import session_factory
from app.main import build_dispatcher
from app.scheduler import reminders as rem
from app.services.seed import seed_defaults
from tests.smoke import FAKE_FORBIDDEN, SENT, FakeSession, cb_update

GROUP = settings.payment_admin_chat_id
U = {name: 555000000 + i for i, name in enumerate(["a", "b", "c", "d", "e", "f", "g", "vip", "life", "far", "busy", "other"])}


def now():
    return datetime.now(timezone.utc)


def to_users():
    return [d for n, d in SENT if n == "SendMessage"]


async def main():
    assert GROUP, "PAYMENT_ADMIN_CHAT_ID berilmagan"
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    async def db_get(model, *where):
        async with session_factory() as s:
            return await s.scalar(select(model).where(*where))

    async def run(fn, label, expect):
        SENT.clear()
        n = await fn(bot)
        msgs = to_users()
        print(f"{'✅' if n == expect else '❌'} {label}: yuborildi={n} (kutilgan {expect}) {[ (m['chat_id'], m['text'][:30]) for m in msgs]}")
        assert n == expect, (label, n, expect)
        return msgs

    async def set_payment(pid, **values):
        async with session_factory() as s:
            await s.execute(update(Payment).where(Payment.id == pid).values(**values))
            await s.commit()

    async def set_user(uid, **values):
        async with session_factory() as s:
            await s.execute(update(User).where(User.id == uid).values(**values))
            await s.commit()

    # ---- tayyorgarlik
    async with session_factory() as s:
        await s.execute(delete(Payment))
        await s.execute(delete(Plan))
        await s.execute(delete(Card))
        await s.execute(delete(User).where(User.id.in_(U.values())))
        for name, uid in U.items():
            s.add(User(id=uid, full_name=name, lang="uz" if name != "b" else "ru"))
        s.add(Card(bank_name="Humo", number="9860 1234 5678 9012", holder="Ali Valiyev"))
        await s.commit()
    await seed_defaults()
    async with session_factory() as s:
        monthly = await s.scalar(select(Plan).where(Plan.name_uz == "Oylik"))

    async def new_payment(uid, status="created", age_min=0, **extra):
        async with session_factory() as s:
            p = Payment(user_id=uid, plan_id=monthly.id, original_amount=39000, amount=39000, status=status, **extra)
            s.add(p)
            await s.flush()
            pid = p.id
            await s.commit()
        await set_payment(pid, created_at=now() - timedelta(minutes=age_min))
        return pid

    # ================= 1) TO'LOVGA UNDASH
    print("--- to'lov eslatmalari")
    p1 = await new_payment(U["a"], age_min=5)
    await run(rem.process_payment_reminders, "5 daqiqa — hali erta", 0)

    await set_payment(p1, created_at=now() - timedelta(minutes=20))
    msgs = await run(rem.process_payment_reminders, "20 daqiqa → 1-eslatma", 1)
    assert "To'lovingizni yakunlang" in msgs[0]["text"] and msgs[0]["chat_id"] == U["a"], msgs
    kb = str(msgs[0]["reply_markup"])
    assert f"pcont:{p1}" in kb and f"pc:{p1}" in kb, kb
    await run(rem.process_payment_reminders, "takroran — yuborilmaydi", 0)

    await set_payment(p1, created_at=now() - timedelta(hours=3))
    msgs = await run(rem.process_payment_reminders, "3 soat → 2-eslatma", 1)
    assert "VIP sizni kutmoqda" in msgs[0]["text"], msgs

    await set_payment(p1, created_at=now() - timedelta(hours=25))
    msgs = await run(rem.process_payment_reminders, "25 soat → 3-eslatma", 1)
    assert "Oxirgi eslatma" in msgs[0]["text"], msgs
    await run(rem.process_payment_reminders, "3 ta eslatmadan keyin to'xtaydi", 0)

    # bot o'chiq turgan: 3 soatlik to'lov — faqat bitta (oxirgi) xabar, ruscha
    p2 = await new_payment(U["b"], age_min=180)
    msgs = await run(rem.process_payment_reminders, "kechikkan: bitta xabar (ru)", 1)
    assert "VIP ждёт вас" in msgs[0]["text"], msgs
    async with session_factory() as s:
        steps = sorted((await s.scalars(select(PaymentReminder.step).where(PaymentReminder.payment_id == p2))).all())
    assert steps == [1, 2], steps

    # eskirgan to'lov yopiladi
    p3 = await new_payment(U["c"], age_min=50 * 60)
    await run(rem.process_payment_reminders, "50 soatlik to'lov — xabarsiz yopiladi", 0)
    assert (await db_get(Payment, Payment.id == p3)).status == "expired"
    assert (await db_get(Payment, Payment.id == p1)).status == "created", "25 soatlik to'lov hali yopilmasligi kerak"

    # chek yuborilgan to'lovga eslatma kerak emas
    await new_payment(U["d"], status="waiting_review", age_min=180)
    await run(rem.process_payment_reminders, "chek yuborilgan — eslatma yo'q", 0)

    # botni bloklagan / banlangan / umrbod
    await set_user(U["e"], is_blocked=True)
    await new_payment(U["e"], age_min=30)
    await run(rem.process_payment_reminders, "bloklagan foydalanuvchi — xabar yo'q", 0)
    await new_payment(U["f"], age_min=30)
    FAKE_FORBIDDEN.add(U["f"])
    await run(rem.process_payment_reminders, "Telegram Forbidden → yuborilmadi", 0)
    FAKE_FORBIDDEN.clear()
    assert (await db_get(User, User.id == U["f"])).is_blocked is True, "Forbidden bo'lganda is_blocked belgilanmadi"

    # ================= 2) VIP TUGASHI
    print("--- VIP eslatmalari")
    uid = U["vip"]
    await set_user(uid, vip_until=now() + timedelta(days=2, hours=12))
    msgs = await run(rem.process_vip_reminders, "VIP 2.5 kundan keyin tugaydi → 3d", 1)
    assert "3 kundan keyin" in msgs[0]["text"] and "vip:plans" in str(msgs[0]["reply_markup"]), msgs
    await run(rem.process_vip_reminders, "3d takror yuborilmaydi", 0)

    await set_user(uid, vip_until=now() + timedelta(hours=20))
    msgs = await run(rem.process_vip_reminders, "20 soat qoldi → 1d", 1)
    assert "ertaga tugaydi" in msgs[0]["text"], msgs
    await run(rem.process_vip_reminders, "1d takror yuborilmaydi", 0)

    await set_user(uid, vip_until=now() - timedelta(hours=1))
    msgs = await run(rem.process_vip_reminders, "tugadi → expired", 1)
    assert "VIP muddati tugadi" in msgs[0]["text"], msgs

    await set_user(uid, vip_until=now() - timedelta(days=2, hours=12))
    msgs = await run(rem.process_vip_reminders, "2.5 kun o'tdi → offer", 1)
    assert "sog'indik" in msgs[0]["text"], msgs

    await set_user(uid, vip_until=now() - timedelta(days=6))
    await run(rem.process_vip_reminders, "6 kun o'tdi — xabar yo'q", 0)

    await set_user(U["far"], vip_until=now() + timedelta(days=10))
    await run(rem.process_vip_reminders, "10 kun qoldi — xabar yo'q", 0)
    await set_user(U["life"], is_lifetime=True, vip_until=now() + timedelta(hours=5))
    await run(rem.process_vip_reminders, "umrbod — xabar yo'q", 0)

    await set_user(U["busy"], vip_until=now() + timedelta(hours=10))
    await new_payment(U["busy"], status="waiting_review", age_min=1, submitted_at=now())
    await run(rem.process_vip_reminders, "to'lov jarayonida — bezovta qilinmaydi", 0)

    # ================= 3) ADMINLARGA
    print("--- admin eslatmalari")
    p5 = await new_payment(U["other"], status="waiting_review", age_min=60, submitted_at=now() - timedelta(minutes=10),
                           review_chat_id=GROUP, review_message_id=77)
    await run(rem.process_admin_reminders, "10 daqiqa — hali erta", 0)
    await set_payment(p5, submitted_at=now() - timedelta(minutes=40))
    msgs = await run(rem.process_admin_reminders, "40 daqiqa → eslatma guruhga", 1)
    assert msgs[0]["chat_id"] == GROUP and f"pv:{p5}" in str(msgs[0]["reply_markup"]), msgs
    assert msgs[0]["reply_parameters"]["message_id"] == 77, msgs
    await run(rem.process_admin_reminders, "takror yuborilmaydi", 0)
    await set_payment(p5, submitted_at=now() - timedelta(minutes=130))
    await run(rem.process_admin_reminders, "130 daqiqa → 2-eslatma", 1)
    await run(rem.process_admin_reminders, "2-eslatma takrorlanmaydi", 0)

    # ================= 3b) eslatmalarni o'chirgan foydalanuvchi
    print("--- eslatmalarni o'chirgan foydalanuvchi")
    async with session_factory() as s:
        s.add(User(id=U["other"] + 100, full_name="quiet", lang="uz", notify_reminders=False,
                   vip_until=now() + timedelta(hours=20)))
        await s.commit()
    await new_payment(U["other"] + 100, age_min=30)
    await run(rem.process_payment_reminders, "eslatmani o'chirgan: to'lov eslatmasi yo'q", 0)
    await run(rem.process_vip_reminders, "eslatmani o'chirgan: VIP eslatmasi yo'q", 0)
    async with session_factory() as s:
        await s.execute(delete(Payment).where(Payment.user_id == U["other"] + 100))
        await s.execute(delete(User).where(User.id == U["other"] + 100))
        await s.commit()

    # ================= 3c) eski loglarni tozalash
    print("--- eski loglarni tozalash")
    from app.db.models import Ad, AdClick, AdView, Movie, Setting, ViewLog
    async with session_factory() as s:   # oldingi (yiqilgan) yurishlardan qolganlarini tozalaymiz
        old_ids = (await s.scalars(select(Movie.id).where(Movie.code == 99001))).all()
        await s.execute(delete(ViewLog).where(ViewLog.movie_id.in_(old_ids)))
        await s.execute(delete(Movie).where(Movie.code == 99001))
        await s.execute(delete(Ad).where(Ad.title == "log-ad"))
        await s.execute(delete(Setting).where(Setting.key == "log_retention_days"))
        await s.commit()
    await rem.cleanup_old_logs(bot, force=True)   # boshqa eski yozuvlar hisobga kirmasin
    async with session_factory() as s:
        mv = Movie(code=99001, type="movie", title_uz="log", views=7)
        ad = Ad(title="log-ad", content_chat_id=1, content_message_id=1, status="paused", views=5)
        s.add_all([mv, ad])
        await s.flush()
        old_t = now() - timedelta(days=200)
        for created in (old_t, old_t, now()):
            s.add(ViewLog(user_id=U["a"], movie_id=mv.id, created_at=created))
            s.add(AdView(ad_id=ad.id, user_id=U["a"], created_at=created))
            s.add(AdClick(ad_id=ad.id, user_id=U["a"], created_at=created))
        await s.commit()
        mv_id, ad_id = mv.id, ad.id
    removed = await rem.cleanup_old_logs(bot, force=True)
    assert removed == {"view_logs": 2, "ad_views": 2, "ad_clicks": 2}, removed
    async with session_factory() as s:
        left = await s.scalar(select(func.count(ViewLog.id)).where(ViewLog.movie_id == mv_id))
        assert left == 1, left
        assert (await s.get(Movie, mv_id)).views == 7 and (await s.get(Ad, ad_id)).views == 5, "umumiy hisoblagichlar o'zgarmasligi kerak"
    print(f"✅ 180 kundan eski yozuvlar o'chirildi {removed}; yangilari va umumiy hisoblagichlar saqlandi")
    # muddat sozlamasi: 10 kun → bugungi qolgan yozuv ham qoladi (10 kundan yangi)
    async with session_factory() as s:
        s.add(Setting(key="log_retention_days", value="300"))
        s.add(ViewLog(user_id=U["a"], movie_id=mv_id, created_at=now() - timedelta(days=250)))
        await s.commit()
    assert (await rem.cleanup_old_logs(bot, force=True))["view_logs"] == 0, "300 kunlik muddatda 250 kunlik yozuv qolishi kerak"
    print("✅ muddat sozlamadan o'qiladi (300 kun: 250 kunlik yozuv saqlandi)")
    assert await rem.cleanup_old_logs(bot) != {} and await rem.cleanup_old_logs(bot) == {}, "kuniga bir marta ishlashi kerak"
    print("✅ tozalash kuniga faqat bir marta ishlaydi")
    async with session_factory() as s:
        await s.execute(delete(Setting).where(Setting.key == "log_retention_days"))
        await s.execute(delete(ViewLog).where(ViewLog.movie_id == mv_id))   # view_logs kinoga cascade bilan bog'lanmagan
        await s.execute(delete(Movie).where(Movie.id == mv_id))
        await s.execute(delete(Ad).where(Ad.id == ad_id))
        await s.commit()

    # ================= 4) tick + pcont
    await rem.tick(bot)
    print("✅ tick() xatosiz ishladi")

    print("--- to'lovni davom ettirish tugmasi")
    p6 = await new_payment(U["a"], age_min=20)
    from tests.smoke import cb_update as cb
    SENT.clear()
    await dp.feed_update(bot, cb(U["a"], f"pcont:{p6}"))
    text = " ".join(d.get("text", "") for d in to_users())
    assert "9860 1234 5678 9012" in text and "39 000" in text, text
    print("✅ pcont: ko'rsatma qayta yuborildi")
    SENT.clear()
    await dp.feed_update(bot, cb(U["a"], f"pcont:{p3}"))
    assert any("endi amal qilmaydi" in d.get("text", "") for d in to_users()), SENT
    print("✅ pcont: eskirgan buyurtma → xabar")
    SENT.clear()
    await dp.feed_update(bot, cb(U["b"], f"pcont:{p6}"))
    assert any("endi amal qilmaydi" in d.get("text", "") or "больше не действует" in d.get("text", "") for d in to_users()), SENT
    print("✅ pcont: begona to'lov rad etildi")

    async with session_factory() as s:
        await s.execute(delete(Payment))
        await s.execute(delete(Card))
        await s.execute(delete(User).where(User.id.in_(U.values())))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
