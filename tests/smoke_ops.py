"""7B smoke-testi: broadcast, statistika, audit log, texnik rejim, eksport, sozlamalar.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_ops
"""
import asyncio
import csv
import io
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, select, update

from app.config import settings
from app.db.models import (
    Ad, AdClick, AdView, Admin, AdminPermission, AuditLog, Ban, Broadcast, Movie, Payment, Plan, PromoCode,
    PromoUse, Referral, Setting, User, ViewLog,
)
from app.db.session import session_factory
from app.main import build_dispatcher
from app.scheduler import reminders as rem
from app.services import broadcast as bc
from app.services import stats as stats_service
from app.services.seed import seed_defaults
from tests.smoke import FAKE_FORBIDDEN, FAKE_RETRY, SENT, FakeSession, cb_update, msg_update

SUPER = next(iter(settings.superusers))
BASE = 100_000_000
now = lambda: datetime.now(timezone.utc)  # noqa: E731


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())
    bc.SEND_PAUSE = 0.001

    async def feed(update_obj, label, quiet=False):
        SENT.clear()
        await dp.feed_update(bot, update_obj)
        if not quiet:
            print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:34]) for n, d in SENT]}")

    async def get(model, *where):
        async with session_factory() as s:
            return await s.scalar(select(model).where(*where))

    async def wipe():
        async with session_factory() as s:
            for model in (AdClick, AdView, Ad, PromoUse, Payment, PromoCode, Referral, Ban, ViewLog, Movie, Broadcast,
                          AuditLog, AdminPermission, Admin, Setting, User):
                await s.execute(delete(model))
            await s.commit()

    await wipe()
    await seed_defaults()

    # ---------------- foydalanuvchilar to'plami
    uid = {}
    async with session_factory() as s:
        def add(name, **kw):
            uid[name] = BASE + len(uid) + 1
            s.add(User(id=uid[name], full_name=name, username=f"u_{name}", **kw))
        for i in range(4):
            add(f"uz{i}", lang="uz")
        for i in range(3):
            add(f"ru{i}", lang="ru")
        for i in range(2):
            add(f"vip{i}", lang="uz", vip_until=now() + timedelta(days=5))
        add("blocked", lang="uz", is_blocked=True)
        add("banned", lang="uz")
        add("forbidden", lang="uz")      # botni bloklagan, lekin bazada hali belgilanmagan
        add("danger", lang="uz")
        await s.flush()
        s.add(Ban(user_id=uid["banned"], reason="t"))
        await s.commit()
        await s.execute(update(User).where(User.id == uid["danger"]).values(full_name="=HYPERLINK(\"http://x\",\"a\")"))
        await s.commit()

    # ================= BROADCAST
    print("--- broadcast")
    await feed(msg_update(SUPER, "📨 Xabar yuborish"), "broadcast bo'limi")
    await feed(msg_update(SUPER, "📨 Yangi xabar"), "yangi xabar → segmentlar")
    kb = [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["inline_keyboard"]
    labels = {r[0]["callback_data"]: r[0]["text"] for r in kb[:-1]}
    # SUPER ham bazaga tushdi (lang yo'q): all = 4+3+2+forbidden+danger+SUPER = 12
    assert "(12)" in labels["bcs:all"] and "(2)" in labels["bcs:vip"] and "(10)" in labels["bcs:non_vip"], labels
    assert "(3)" in labels["bcs:ru"] and "(8)" in labels["bcs:uz"], labels
    print(f"   segment sonlari: {labels}")

    await feed(cb_update(SUPER, "bcs:non_vip"), "segment: VIP bo'lmaganlar")
    await feed(msg_update(SUPER, "REKLAMA XABARI"), "xabar matni")
    await feed(msg_update(SUPER, "xato-format"), "tugma formati xato")
    assert any("belgisi yo'q" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "Sayt | https://example.com"), "tugma → ko'rinish va tasdiq")
    assert copies() and any("Yuborish (10 kishiga)" in str(d.get("reply_markup")) for n, d in SENT), SENT

    FAKE_FORBIDDEN.add(uid["forbidden"])
    FAKE_RETRY[uid["uz0"]] = 1          # bir marta flood xatosi — qayta uriniladi
    await feed(cb_update(SUPER, "bcgo"), "yuborish boshlandi")
    row = await get(Broadcast, Broadcast.segment == "non_vip")
    assert row and row.id in bc.RUNNING or (await get(Broadcast, Broadcast.id == row.id)).status == "done"
    await feed(msg_update(SUPER, "📨 Yangi xabar"), "ishlayotganda yangisini boshlab bo'lmaydi", quiet=True) if bc.RUNNING else None
    if row.id in bc.RUNNING:
        await asyncio.wait_for(bc.RUNNING[row.id], 30)
    done = await get(Broadcast, Broadcast.id == row.id)
    got = {d["chat_id"] for d in [x for n, x in SENT if n == "CopyMessage"]}  # SENT yangi feed bilan tozalangan bo'lishi mumkin
    print(f"   natija: status={done.status} total={done.total} sent={done.sent} failed={done.failed}")
    assert done.status == "done" and done.total == 10, done
    assert done.sent == 9 and done.failed == 1, done           # forbidden: 1 ta xato; flood qayta urinildi
    assert (await get(User, User.id == uid["forbidden"])).is_blocked is True, "bloklagan foydalanuvchi belgilanmadi"
    assert (await get(User, User.id == uid["vip0"])).is_blocked is False
    FAKE_FORBIDDEN.clear()

    # to'g'ri odamlarga bordimi — alohida qisqa broadcast bilan kuzatamiz (segment: vip)
    SENT.clear()
    await feed(msg_update(SUPER, "📨 Yangi xabar"), "yangi xabar", quiet=True)
    await feed(cb_update(SUPER, "bcs:vip"), "segment: VIP", quiet=True)
    await feed(msg_update(SUPER, "VIP XABAR"), "matn", quiet=True)
    await feed(msg_update(SUPER, "-"), "tugmasiz", quiet=True)
    SENT.clear()
    await dp.feed_update(bot, cb_update(SUPER, "bcgo"))
    row2 = await get(Broadcast, Broadcast.segment == "vip")
    while row2.id in bc.RUNNING:
        await asyncio.wait_for(bc.RUNNING[row2.id], 30)
    recipients = sorted(d["chat_id"] for d in copies())
    assert recipients == sorted([uid["vip0"], uid["vip1"]]), recipients
    assert all(d.get("reply_markup") is None for d in copies()), "tugmasiz xabarga tugma qo'shilgan"
    print("✅ faqat VIP foydalanuvchilarga yuborildi (bloklangan va banlanganlarga yo'q)")

    # ---- to'xtatish
    async with session_factory() as s:
        for i in range(70):
            s.add(User(id=BASE + 1000 + i, full_name=f"f{i}", lang="uz"))
        await s.commit()
    bc.SEND_PAUSE = 0.03
    await feed(msg_update(SUPER, "📨 Yangi xabar"), "yangi xabar", quiet=True)
    await feed(cb_update(SUPER, "bcs:all"), "segment: hammasi", quiet=True)
    await feed(msg_update(SUPER, "KATTA XABAR"), "matn", quiet=True)
    await feed(msg_update(SUPER, "-"), "tugmasiz", quiet=True)
    await feed(cb_update(SUPER, "bcgo"), "katta broadcast boshlandi", quiet=True)
    row3 = await get(Broadcast, Broadcast.segment == "all")
    await asyncio.sleep(0.3)
    assert row3.id in bc.RUNNING, "broadcast hali ishlab turishi kerak"
    await feed(msg_update(SUPER, "📨 Yangi xabar"), "ishlayotganda yangi xabar")
    assert any("yuborilmoqda" in x for x in texts()), SENT
    await feed(cb_update(SUPER, f"bcstop:{row3.id}"), "to'xtatish tugmasi")
    await asyncio.wait_for(bc.RUNNING[row3.id], 30)
    stopped = await get(Broadcast, Broadcast.id == row3.id)
    assert stopped.status == "cancelled" and 0 < stopped.sent < stopped.total, stopped
    print(f"✅ to'xtatildi: {stopped.sent}/{stopped.total} yuborilgan edi")
    bc.SEND_PAUSE = 0.001
    async with session_factory() as s:
        await s.execute(delete(User).where(User.id >= BASE + 1000))
        s.add(Broadcast(created_by=SUPER, segment="all", source_chat_id=1, source_message_id=1, status="running"))
        await s.commit()
    assert await bc.recover_interrupted() == 1
    print("✅ qayta ishga tushganda yarim qolgan broadcast bekor qilindi")
    await feed(msg_update(SUPER, "📜 Xabarlar tarixi"), "tarix")
    assert any("non_vip" in x or "VIP bo'lmaganlar" in x for x in texts()), SENT

    # ================= STATISTIKA
    print("--- statistika")
    async with session_factory() as s:
        plans = {p.name_uz: p for p in (await s.scalars(select(Plan))).all()}
        movies = []
        for code, title in ((1000, "Top Kino"), (1001, "Ikkinchi")):
            m = Movie(code=code, type="movie", title_uz=title, views=0)
            s.add(m)
            movies.append(m)
        await s.flush()
        for _ in range(3):
            s.add(ViewLog(user_id=uid["uz0"], movie_id=movies[0].id))
        s.add(ViewLog(user_id=uid["uz1"], movie_id=movies[1].id))
        old = ViewLog(user_id=uid["uz1"], movie_id=movies[0].id)
        s.add(old)
        await s.flush()
        old.created_at = now() - timedelta(days=40)
        # to'lovlar: bugun 2 ta tasdiqlangan, 40 kun oldin 1 ta, 1 ta kutilmoqda
        for who, plan, when in (("uz0", "Oylik", now()), ("uz1", "Haftalik", now()), ("uz2", "Kunlik", now() - timedelta(days=40))):
            s.add(Payment(user_id=uid[who], plan_id=plans[plan].id, original_amount=plans[plan].price, amount=plans[plan].price,
                          status="approved", reviewed_at=when))
        s.add(Payment(user_id=uid["ru0"], plan_id=plans["Oylik"].id, original_amount=39000, amount=39000, status="waiting_review"))
        # manbalar
        for who, src in (("uz0", "ig_reel1"), ("uz1", "ig_reel1"), ("uz2", "ig_reel2")):
            await s.execute(update(User).where(User.id == uid[who]).values(source=src))
        s.add(Referral(referrer_id=uid["uz0"], referred_id=uid["uz1"], rewarded=True, bonus_days=3))
        await s.commit()
    await stats_service.note_vip_lock(uid["uz0"])   # qulfni ko'rdi va to'ladi
    await stats_service.note_vip_lock(uid["ru1"])   # qulfni ko'rdi, to'lamadi

    await feed(msg_update(SUPER, "📊 Statistika"), "statistika (bugun)")
    st = " ".join(texts())
    assert "Tasdiqlangan: <b>2</b> ta • <b>54 000</b> so'm" in st, st
    assert "1000 — Top Kino: 3" in st and "1001 — Ikkinchi: 1" in st, st
    assert "ig_reel1: 2" in st and "Referallar: <b>1</b>" in st, st
    assert "Qulfni ko'rganlar (noyob): <b>2</b> • ulardan VIP olganlar: <b>1</b> (50.0%)" in st, st
    assert "Kutilmoqda: 1" in st and "Haftalik: 1 ta — 15 000" in st, st
    await feed(cb_update(SUPER, "st:all"), "davr: hammasi")
    st_all = [d for n, d in SENT if n == "EditMessageText"][-1]["text"]
    assert "Tasdiqlangan: <b>3</b> ta" in st_all and "Ko'rishlar</b>\n• Jami: <b>5</b>" in st_all, st_all  # 4 ta bugun + 1 eski
    assert "1000 — Top Kino: 4" in st_all, st_all
    await feed(cb_update(SUPER, "st:7d"), "davr: 7 kun")
    st7 = [d for n, d in SENT if n == "EditMessageText"][-1]["text"]
    assert "oxirgi 7 kun" in st7 and "█" in st7, st7

    # faqat «stats» ruxsati bor admin
    async with session_factory() as s:
        s.add(Admin(id=BASE + 5000))
        s.add(AdminPermission(admin_id=BASE + 5000, permission="stats"))
        await s.commit()
    await feed(msg_update(BASE + 5000, "📊 Statistika"), "stats ruxsatli admin")
    assert any("Statistika" in x for x in texts()), SENT
    await feed(msg_update(BASE + 5000, "📨 Xabar yuborish"), "broadcast ruxsatisiz")
    assert any("ruxsat yo'q" in x for x in texts()), SENT

    # ================= AUDIT LOG
    print("--- audit log")
    await feed(msg_update(SUPER, "🧾 Audit log"), "audit log")
    assert any("broadcast.start" in x for x in texts()), SENT
    async with session_factory() as s:
        for i in range(25):
            s.add(AuditLog(admin_id=SUPER, action=f"test.action{i}"))
        await s.commit()
    await feed(msg_update(SUPER, "🧾 Audit log"), "audit 1-sahifa")
    assert "test.action24" in " ".join(texts()) and any("au:1" in str(d.get("reply_markup")) for _, d in SENT), SENT
    await feed(cb_update(SUPER, "au:1"), "audit 2-sahifa")
    page2 = [d for n, d in SENT if n == "EditMessageText"][-1]["text"]
    assert "test.action14" in page2 and "test.action24" not in page2, page2
    await feed(msg_update(BASE + 5000, "🧾 Audit log"), "oddiy admin audit ko'ra olmaydi")
    assert any("ruxsat yo'q" in x for x in texts()), SENT

    # ================= TEXNIK REJIM
    print("--- texnik rejim")
    await feed(msg_update(SUPER, "🛠 Texnik rejim"), "texnik rejim")
    await feed(cb_update(SUPER, "mt:toggle"), "yoqildi")
    assert any("YOQILGAN" in x for x in texts()), SENT
    await feed(msg_update(uid["uz0"], "salom"), "foydalanuvchi: texnik ishlar")
    assert any("texnik ishlar" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "/admin"), "admin rejim paytida ishlaydi")
    assert any("Admin panel" in x for x in texts()), SENT
    await feed(cb_update(SUPER, "mt:toggle"), "o'chirildi")
    await feed(msg_update(uid["uz0"], "salom"), "foydalanuvchi: odatdagidek")
    assert not any("texnik ishlar" in x for x in texts()), SENT

    # ================= EKSPORT
    print("--- eksport")
    await feed(msg_update(SUPER, "📤 Eksport"), "eksport menyusi")
    for kind in ("users", "payments", "movies"):
        await feed(cb_update(SUPER, f"ex:{kind}"), f"eksport: {kind}", quiet=True)
        doc = [d for n, d in SENT if n == "SendDocument"]
        assert doc, f"{kind}: fayl yuborilmadi"
        data = doc[0]["document"].data
        assert data.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM yo'q"
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        print(f"✅ {kind}.csv: {len(rows) - 1} qator, ustunlar: {rows[0][:4]}...")
        if kind == "users":
            body = "\n".join(",".join(r) for r in rows)
            assert "'=HYPERLINK" in body and ',=HYPERLINK' not in body, "CSV formula himoyasi ishlamadi"
            assert len(rows) - 1 >= 12
        if kind == "movies":
            assert len(rows) - 1 == 2
    print("✅ CSV formula-injection himoyasi ishladi")
    await feed(msg_update(BASE + 5000, "📤 Eksport"), "oddiy admin eksport qila olmaydi")
    assert not any(n == "SendDocument" for n, _ in SENT)

    # ================= SOZLAMALAR
    print("--- sozlamalar")
    await feed(msg_update(SUPER, "🛠 Bot sozlamalari"), "bot sozlamalari (admin)")
    await feed(cb_update(SUPER, "sge:remind_pay_minutes"), "eslatma vaqtlari", quiet=True)
    await feed(msg_update(SUPER, "abc"), "noto'g'ri qiymat")
    assert any("vergul" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "10, 1 ,5"), "to'g'ri qiymat")
    async with session_factory() as s:
        assert await rem._pay_schedule(s) == [1, 5, 10], "eslatma jadvali sozlamadan o'qilmadi"
    print("✅ eslatma jadvali sozlamadan o'qildi: [1, 5, 10]")

    await feed(cb_update(SUPER, "sge:support_contact"), "aloqa", quiet=True)
    await feed(msg_update(SUPER, "salom"), "noto'g'ri aloqa")
    assert any("@username" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "@new_support"), "yangi aloqa")
    await feed(msg_update(uid["uz0"], "📞 Aloqa"), "foydalanuvchi: aloqa")
    assert any("@new_support" in x for x in texts()), SENT

    await feed(cb_update(SUPER, "sge:text_welcome_uz"), "salomlashuv", quiet=True)
    await feed(msg_update(SUPER, "Salom {bad}!"), "noto'g'ri shablon")
    assert any("{name}" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "Xush kelibsiz, {name}! 🎬"), "yangi salomlashuv")
    await feed(msg_update(BASE + 7000, "/start"), "yangi foydalanuvchi", quiet=True)
    await feed(cb_update(BASE + 7000, "lang:uz"), "til → maxsus salomlashuv")
    assert any("Xush kelibsiz, Tester! 🎬" in x for x in texts()), SENT
    await feed(cb_update(SUPER, "sgr:text_welcome_uz"), "standartga qaytarish")
    await feed(msg_update(uid["uz1"], "/start"), "standart salomlashuv")
    assert any("Assalomu alaykum" in x for x in texts()), SENT

    actions = {a for (a,) in (await rows_of(AuditLog.action))}
    for needed in ("broadcast.start", "broadcast.stop", "maintenance", "export", "setting.edit", "setting.reset"):
        assert needed in actions, f"audit logda {needed} yo'q"
    print("✅ audit log: barcha amallar yozilgan")

    await wipe()
    await redis.flushdb()
    print("\nHAMMASI OK")


async def rows_of(column):
    async with session_factory() as s:
        return (await s.execute(select(column).distinct())).all()


if __name__ == "__main__":
    asyncio.run(main())
