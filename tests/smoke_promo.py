"""6-bosqich smoke-testi: referal va promo-kodlar.

    docker compose run --rm --no-deps -e PAYMENT_ADMIN_CHAT_ID=-1009990000001 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_promo
"""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, select, update

from app.config import settings
from app.db.models import (
    Ban, Card, Movie, Payment, Plan, PromoCode, PromoUse, Referral, RequiredChannel, Setting, User, VideoFile,
)
from app.db.session import session_factory
from app.main import build_dispatcher
from app.scheduler import reminders as rem
from app.services import promos
from app.services.seed import seed_defaults
from tests.smoke import FAKE_MEMBERS, SENT, FakeSession, cb_update, msg_update, photo_update

ADMIN = next(iter(settings.superusers))
IDS = {n: 444000000 + i for i, n in enumerate(["ref", "n1", "n2", "n3", "n4", "n5", "banref", "nb", "u1", "u2", "u3", "u4"])}
CHAN = -1001000000077


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


async def main():
    assert settings.payment_admin_chat_id, "PAYMENT_ADMIN_CHAT_ID berilmagan"
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    async def feed(update_obj, label, quiet=False):
        SENT.clear()
        await dp.feed_update(bot, update_obj)
        if not quiet:
            print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:34]) for n, d in SENT]}")

    async def get(model, *where):
        async with session_factory() as s:
            return await s.scalar(select(model).where(*where))

    async def user_row(name):
        return await get(User, User.id == IDS[name])

    async def cleanup():
        async with session_factory() as s:
            for model in (PromoUse, Payment, PromoCode, Referral, Ban, RequiredChannel, Movie, Card):
                await s.execute(delete(model))
            await s.execute(delete(Setting).where(Setting.key == "ref_bonus_days"))
            await s.execute(delete(User).where(User.id.in_(IDS.values())))
            await s.commit()

    await cleanup()
    async with session_factory() as s:
        for n in ("ref", "banref"):
            s.add(User(id=IDS[n], full_name=n, lang="uz"))
        movie = Movie(code=1000, type="movie", title_uz="Kino", views=0)
        s.add(movie)
        await s.flush()
        s.add(VideoFile(movie_id=movie.id, lang="uz", storage_chat_id=-1001234567890, message_id=5))
        s.add(Card(bank_name="Humo", number="9860 1234 5678 9012", holder="Ali"))
        await s.commit()
    await seed_defaults()
    async with session_factory() as s:
        plans = {p.name_uz: p for p in (await s.scalars(select(Plan))).all()}
    monthly, weekly, daily = plans["Oylik"], plans["Haftalik"], plans["Kunlik"]

    async def register(name, start="/start", lang="uz"):
        await feed(msg_update(IDS[name], start), f"{name}: {start}", quiet=True)
        await feed(cb_update(IDS[name], f"lang:{lang}"), f"{name}: til", quiet=True)

    # ================= REFERAL
    print("--- referal")
    now = datetime.now(timezone.utc)
    await register("n1", f"/start ref_{IDS['ref']}")
    assert (await user_row("n1")).referrer_id == IDS["ref"]
    await feed(msg_update(IDS["n1"], "salom"), "n1 hali kod yubormadi", quiet=True)
    assert await get(Referral, Referral.referred_id == IDS["n1"]) is None, "kinodan oldin hisoblanmasligi kerak"
    await feed(msg_update(IDS["n1"], "1000"), "n1 kod yubordi")
    ref_row = await get(Referral, Referral.referred_id == IDS["n1"])
    assert ref_row and ref_row.rewarded and ref_row.bonus_days == 1, ref_row
    ref = await user_row("ref")
    assert ref.vip_until and timedelta(hours=23) < ref.vip_until - now < timedelta(days=1, minutes=1), ref.vip_until
    await feed(msg_update(IDS["n1"], "1000"), "n1 yana kod yubordi (bonus takrorlanmaydi)", quiet=True)
    assert (await user_row("ref")).vip_until == ref.vip_until
    # taklif qiluvchiga xabar borganini tekshirish uchun qayta ishga tushiramiz
    await register("n2", f"/start ref_{IDS['ref']}")
    await feed(msg_update(IDS["n2"], "1000"), "n2 kod yubordi")
    assert any(n == "SendMessage" and d["chat_id"] == IDS["ref"] and "VIP" in d["text"] for n, d in SENT), SENT
    assert abs(((await user_row("ref")).vip_until - ref.vip_until) - timedelta(days=1)) < timedelta(seconds=5), "n2 uchun +1 kun berilmadi"

    # noma'lum / o'zini taklif qilish
    await register("n3", "/start ref_999999999999")
    assert (await user_row("n3")).referrer_id is None

    # banlangan taklif qiluvchi
    async with session_factory() as s:
        s.add(Ban(user_id=IDS["banref"], reason="t"))
        await s.commit()
    await register("nb", f"/start ref_{IDS['banref']}")
    await feed(msg_update(IDS["nb"], "1000"), "banlangan referrerning taklifi")
    rb = await get(Referral, Referral.referred_id == IDS["nb"])
    assert rb and not rb.rewarded and (await user_row("banref")).vip_until is None, rb

    # majburiy obuna: o'tmaguncha hisoblanmaydi
    async with session_factory() as s:
        s.add(RequiredChannel(chat_id=CHAN, title="Kanal", kind="public", invite_link="https://t.me/x"))
        await s.commit()
    await register("n4", f"/start ref_{IDS['ref']}")
    await feed(msg_update(IDS["n4"], "1000"), "n4: obuna talab qilinadi")
    assert not copies() and await get(Referral, Referral.referred_id == IDS["n4"]) is None
    FAKE_MEMBERS[(CHAN, IDS["n4"])] = "member"
    await feed(cb_update(IDS["n4"], "chk:1000"), "n4: obuna bo'ldi → hisoblandi")
    assert copies() and await get(Referral, Referral.referred_id == IDS["n4"]) is not None
    async with session_factory() as s:
        await s.execute(delete(RequiredChannel))
        await s.commit()

    # foydalanuvchi ekrani
    await feed(msg_update(IDS["ref"], "🤝 Do'stlarni taklif qilish"), "referal ekrani")
    info = " ".join(texts())
    assert f"start=ref_{IDS['ref']}" in info and "Taklif qilganlar: <b>3</b>" in info, info

    # admin: bonusni o'zgartirish
    await feed(msg_update(ADMIN, "🤝 Referal"), "admin referal")
    await feed(msg_update(ADMIN, "✏️ Bonusni o'zgartirish"), "bonus o'zgartirish")
    await feed(msg_update(ADMIN, "abc"), "noto'g'ri qiymat")
    assert any("raqam" in x for x in texts())
    await feed(msg_update(ADMIN, "3"), "bonus = 3")
    await register("n5", f"/start ref_{IDS['ref']}")
    before = (await user_row("ref")).vip_until
    await feed(msg_update(IDS["n5"], "1000"), "n5 (3 kunlik bonus)", quiet=True)
    assert abs(((await user_row("ref")).vip_until - before) - timedelta(days=3)) < timedelta(seconds=5)
    await feed(msg_update(ADMIN, "🏆 Eng ko'p taklif qilganlar"), "top")
    assert any(f"{IDS['ref']}" in x for x in texts()), SENT
    # 0 = o'chirish
    await feed(msg_update(ADMIN, "✏️ Bonusni o'zgartirish"), "bonus o'zgartirish", quiet=True)
    await feed(msg_update(ADMIN, "0"), "bonus = 0 (o'chirildi)")
    await feed(msg_update(IDS["ref"], "🤝 Do'stlarni taklif qilish"), "referal o'chiq ekrani")
    assert any("o'chirilgan" in x for x in texts()), SENT

    # ================= PROMO (admin yaratadi)
    print("--- promo-kod yaratish")
    await feed(msg_update(ADMIN, "🎟 Promo-kodlar"), "admin promo")
    await feed(msg_update(ADMIN, "➕ Promo-kod qo'shish"), "yangi promo", quiet=True)
    await feed(msg_update(ADMIN, "sale20"), "kod")
    await feed(cb_update(ADMIN, "pk:percent"), "tur: foiz")
    await feed(msg_update(ADMIN, "95"), "95% — chegaradan tashqari")
    assert any("gacha" in x for x in texts())
    for step, value in (("qiymat", "20"), ("limit", "2"), ("muddat", "30")):
        await feed(msg_update(ADMIN, value), step, quiet=True)
    await feed(cb_update(ADMIN, "ppdone"), "tariflar: hammasi")
    await feed(cb_update(ADMIN, "psave"), "saqlash")
    sale = await get(PromoCode, PromoCode.code == "SALE20")
    assert sale and sale.kind == "percent" and sale.value == 20 and sale.max_uses == 2 and sale.expires_at, sale

    await feed(msg_update(ADMIN, "➕ Promo-kod qo'shish"), "yangi promo", quiet=True)
    await feed(msg_update(ADMIN, "SALE20"), "takroriy kod")
    assert any("allaqachon" in x for x in texts())
    await feed(msg_update(ADMIN, "FREE3"), "kod", quiet=True)
    await feed(cb_update(ADMIN, "pk:free_days"), "tur: bepul kun", quiet=True)
    for value in ("3", "5", "-"):
        await feed(msg_update(ADMIN, value), "qiymat", quiet=True)
    assert any("Tekshiring" in x for x in texts()), SENT  # bepul kunda tarif tanlash bosqichi o'tkazib yuboriladi
    await feed(cb_update(ADMIN, "psave"), "FREE3 saqlandi")
    free = await get(PromoCode, PromoCode.code == "FREE3")
    assert free and free.kind == "free_days" and free.expires_at is None and free.plan_ids is None

    await feed(msg_update(ADMIN, "➕ Promo-kod qo'shish"), "yangi promo", quiet=True)
    await feed(msg_update(ADMIN, "MINUS5K"), "kod", quiet=True)
    await feed(cb_update(ADMIN, "pk:amount"), "tur: summa", quiet=True)
    for value in ("5000", "-", "-"):
        await feed(msg_update(ADMIN, value), "qiymat", quiet=True)
    await feed(cb_update(ADMIN, f"ppl:{monthly.id}"), "faqat Oylik")
    await feed(cb_update(ADMIN, "ppdone"), "davom", quiet=True)
    await feed(cb_update(ADMIN, "psave"), "MINUS5K saqlandi")
    minus = await get(PromoCode, PromoCode.code == "MINUS5K")
    assert minus.plan_ids == [monthly.id] and minus.max_uses is None, minus

    await feed(msg_update(ADMIN, "📋 Promo-kodlar"), "ro'yxat")
    assert any("SALE20" in x and "FREE3" in x for x in texts()), SENT

    # ================= PROMO (foydalanuvchi)
    print("--- promo-kod ishlatish")
    for n in ("u1", "u2", "u3", "u4"):
        await register(n)

    # bepul kunlar
    await feed(msg_update(IDS["u1"], "🎟 Promo-kod"), "u1 promo menyu")
    await feed(msg_update(IDS["u1"], "yoq-kod"), "mavjud emas")
    assert any("topilmadi" in x for x in texts())
    await feed(msg_update(IDS["u1"], "free3"), "FREE3 (kichik harf)")
    u1 = await user_row("u1")
    assert u1.vip_until and timedelta(days=2, hours=23) < u1.vip_until - datetime.now(timezone.utc) < timedelta(days=3, minutes=1)
    await feed(msg_update(IDS["u1"], "🎟 Promo-kod"), "u1 qayta", quiet=True)
    await feed(msg_update(IDS["u1"], "FREE3"), "u1 ikkinchi marta")
    assert any("allaqachon" in x for x in texts()), SENT
    assert (await get(PromoCode, PromoCode.code == "FREE3")).used_count == 1

    # foizli: biriktiriladi, tariflarda chegirmali narx, to'lov
    await feed(msg_update(IDS["u2"], "🎟 Promo-kod"), "u2 promo", quiet=True)
    await feed(msg_update(IDS["u2"], "SALE20"), "u2 SALE20")
    assert any("qabul qilindi" in x for x in texts()), SENT
    kb = [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["inline_keyboard"]
    labels = [r[0]["text"] for r in kb]
    assert any("31 200" in x and "🏷" in x for x in labels), labels  # 39000 − 20%
    await feed(cb_update(IDS["u2"], f"pl:{monthly.id}"), "u2 Oylik tanladi")
    text = " ".join(texts())
    assert "31 200" in text and "SALE20" in text and "39 000" in text, text
    pay = await get(Payment, Payment.user_id == IDS["u2"])
    assert pay.amount == 31200 and pay.original_amount == 39000 and pay.promo_id == sale.id, pay
    assert (await get(PromoCode, PromoCode.id == sale.id)).used_count == 1
    assert await redis.get(f"promo:{IDS['u2']}") is None, "ishlatilgan promo biriktirilgan holda qolmasligi kerak"

    # bekor qilsa limit qaytadi
    await feed(cb_update(IDS["u2"], f"pc:{pay.id}"), "u2 bekor qildi")
    assert (await get(PromoCode, PromoCode.id == sale.id)).used_count == 0, "limit qaytarilmadi"
    assert await get(PromoUse, PromoUse.payment_id == pay.id) is None

    # rad etilsa limit qaytadi, tasdiqlansa qoladi
    async def buy(name, plan, promo_code):
        await feed(msg_update(IDS[name], "🎟 Promo-kod"), "promo", quiet=True)
        await feed(msg_update(IDS[name], promo_code), "promo", quiet=True)
        await feed(cb_update(IDS[name], f"pl:{plan.id}"), "tarif", quiet=True)
        await feed(photo_update(IDS[name]), "chek", quiet=True)
        return await get(Payment, Payment.user_id == IDS[name], Payment.status == "waiting_review")

    p_rej = await buy("u2", monthly, "SALE20")
    assert (await get(PromoCode, PromoCode.id == sale.id)).used_count == 1
    await feed(cb_update(ADMIN, f"pr:{p_rej.id}"), "rad etish menyusi", quiet=True)
    await feed(cb_update(ADMIN, f"prr:{p_rej.id}:1"), "rad etildi")
    assert (await get(PromoCode, PromoCode.id == sale.id)).used_count == 0, "rad etilganda limit qaytmadi"

    p_ok1 = await buy("u2", monthly, "SALE20")
    await feed(cb_update(ADMIN, f"pa:{p_ok1.id}"), "tasdiqlandi")
    assert (await get(PromoCode, PromoCode.id == sale.id)).used_count == 1
    p_ok2 = await buy("u3", weekly, "SALE20")
    assert p_ok2.amount == 12000, p_ok2.amount  # 15000 − 20%
    await feed(cb_update(ADMIN, f"pa:{p_ok2.id}"), "tasdiqlandi 2", quiet=True)
    assert (await get(PromoCode, PromoCode.id == sale.id)).used_count == 2

    # limit tugadi
    await feed(msg_update(IDS["u4"], "🎟 Promo-kod"), "u4 promo", quiet=True)
    await feed(msg_update(IDS["u4"], "SALE20"), "limit tugagan promo")
    assert any("limiti tugagan" in x for x in texts()), SENT

    # summali, faqat Oylik uchun: Haftalikka chegirma yo'q, promo saqlanib qoladi
    await feed(msg_update(IDS["u4"], "🎟 Promo-kod"), "u4 promo", quiet=True)
    await feed(msg_update(IDS["u4"], "MINUS5K"), "MINUS5K")
    await feed(cb_update(IDS["u4"], f"pl:{weekly.id}"), "u4 Haftalik (promo mos emas)")
    p_week = await get(Payment, Payment.user_id == IDS["u4"], Payment.status == "created")
    assert p_week.amount == 15000 and p_week.promo_id is None, p_week
    assert await redis.get(f"promo:{IDS['u4']}") is not None, "mos kelmagan tarifda promo yo'qolmasligi kerak"
    await feed(cb_update(IDS["u4"], f"pl:{monthly.id}"), "u4 Oylik (promo mos)")
    p_month = await get(Payment, Payment.user_id == IDS["u4"], Payment.status == "created")
    assert p_month.amount == 34000 and p_month.promo_id == minus.id, p_month
    # eski created to'lov (Haftalik) bekor bo'ldi
    assert (await get(Payment, Payment.id == p_week.id)).status == "cancelled"

    # muddati o'tgan / to'xtatilgan
    async with session_factory() as s:
        await s.execute(update(PromoCode).where(PromoCode.id == free.id).values(max_uses=50, expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
        await s.commit()
    await feed(msg_update(IDS["u3"], "🎟 Promo-kod"), "promo", quiet=True)
    await feed(msg_update(IDS["u3"], "FREE3"), "muddati o'tgan promo")
    assert any("muddati tugagan" in x for x in texts()), SENT
    await feed(cb_update(ADMIN, f"pmx:{minus.id}"), "admin: MINUS5K to'xtatildi", quiet=True)
    assert (await get(PromoCode, PromoCode.id == minus.id)).is_active is False
    await feed(msg_update(IDS["u3"], "🎟 Promo-kod"), "promo", quiet=True)
    await feed(msg_update(IDS["u3"], "MINUS5K"), "to'xtatilgan promo")
    assert any("topilmadi" in x for x in texts()), SENT
    await feed(msg_update(IDS["u3"], "/start"), "menyuga qaytish", quiet=True)

    # o'chirish: to'lovlarda ishlatilgan — faqat to'xtatiladi
    await feed(cb_update(ADMIN, f"pmd:{sale.id}:ok"), "SALE20 o'chirish urinishi")
    assert (await get(PromoCode, PromoCode.id == sale.id)) is not None, "to'lovda ishlatilgan promo o'chib ketdi"

    # ================= ESKIRGAN TO'LOV LIMITNI QAYTARADI
    print("--- eskirish")
    async with session_factory() as s:
        promo2 = PromoCode(code="EXP1", kind="percent", value=10, max_uses=5, used_count=1)
        s.add(promo2)
        await s.flush()
        p = Payment(user_id=IDS["u4"], plan_id=monthly.id, original_amount=39000, amount=35100, promo_id=promo2.id, status="created")
        s.add(p)
        await s.flush()
        s.add(PromoUse(promo_id=promo2.id, user_id=IDS["u4"], payment_id=p.id))
        pid, promo2_id = p.id, promo2.id
        await s.commit()
        await s.execute(update(Payment).where(Payment.id == pid).values(created_at=datetime.now(timezone.utc) - timedelta(hours=60)))
        await s.commit()
    await rem.process_payment_reminders(bot)
    assert (await get(Payment, Payment.id == pid)).status == "expired"
    assert (await get(PromoCode, PromoCode.id == promo2_id)).used_count == 0, "eskirgan to'lovda limit qaytmadi"
    print("✅ eskirgan to'lov promo limitini qaytardi")

    # chegirma pol narxi
    p90 = PromoCode(kind="percent", value=90, plan_ids=None)
    assert promos.discount_for(p90, daily) == 2000, promos.discount_for(p90, daily)  # 3000 → kamida 1000 qoladi
    print("✅ minimal narx (1 000) himoyasi ishladi")

    await cleanup()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
