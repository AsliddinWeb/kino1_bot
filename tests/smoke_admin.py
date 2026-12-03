"""7A smoke-testi: reklama, foydalanuvchilar, ban, adminlar va ruxsatlar.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 -e THROTTLE_LIMIT=1000 \
        -e WEBHOOK_BASE_URL=https://kino1.neonsoft.uz -e WEBHOOK_SECRET=testsecret \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_admin
"""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.types import (
    Chat, Message, MessageOriginHiddenUser, MessageOriginUser, SharedUser, Update, User as TgUser, UsersShared,
)
from aiohttp.test_utils import TestClient, TestServer
from redis.asyncio import Redis
from sqlalchemy import delete, select, update

from app.config import settings
from app.db.models import (
    Ad, AdClick, AdView, Admin, AdminPermission, AuditLog, Ban, Movie, Payment, StorageChannel, User, VideoFile, ViewLog,
)
from app.db.session import session_factory
from app.services.storage import seed_from_env
from app.main import build_dispatcher
from app.services import ads as ads_service
from app.web import build_web_app
from tests import smoke
from tests.smoke import SENT, FakeSession, cb_update, msg_update

SUPER = next(iter(settings.superusers))
IDS = {n: 333000000 + i for i, n in enumerate(["u1", "u2", "vip", "adm", "victim", "other", "stub", "fwd", "pick"])}
STORAGE = settings.storage_channels[0]


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


def forward_user_update(admin_id: int, target_id: int) -> Update:
    smoke._mid += 1
    now = datetime.now(timezone.utc)
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=now, chat=Chat(id=admin_id, type="private"),
            from_user=TgUser(id=admin_id, is_bot=False, first_name="A"), text="salom",
            forward_origin=MessageOriginUser(
                type="user", date=now, sender_user=TgUser(id=target_id, is_bot=False, first_name="Fwd")
            ),
        ),
    )


def hidden_forward_update(admin_id: int, text: str) -> Update:
    """Yuboruvchi maxfiylik sozlamasida akkauntini yashirgan: ID kelmaydi, faqat ism."""
    smoke._mid += 1
    now = datetime.now(timezone.utc)
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=now, chat=Chat(id=admin_id, type="private"),
            from_user=TgUser(id=admin_id, is_bot=False, first_name="A"), text=text,
            forward_origin=MessageOriginHiddenUser(type="hidden_user", date=now, sender_user_name="Yashirin"),
        ),
    )


def pick_update(admin_id: int, target_id: int, request_id: int) -> Update:
    """«Telegramdan tanlash» tugmasi orqali tanlangan odam."""
    smoke._mid += 1
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=datetime.now(timezone.utc), chat=Chat(id=admin_id, type="private"),
            from_user=TgUser(id=admin_id, is_bot=False, first_name="A"),
            users_shared=UsersShared(
                request_id=request_id, users=[SharedUser(user_id=target_id, first_name="Tanlangan", username="tanlangan_u")]
            ),
        ),
    )


async def main():
    assert STORAGE and settings.webhook_base_url, "STORAGE_CHANNEL_IDS va WEBHOOK_BASE_URL kerak"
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

    async def cleanup():
        async with session_factory() as s:
            for model in (AdClick, AdView, Ad, Ban, AdminPermission, Admin, ViewLog, Payment, Movie, AuditLog, StorageChannel):
                await s.execute(delete(model))
            await s.execute(delete(User).where(User.id.in_(IDS.values())))
            await s.commit()

    await cleanup()
    await seed_from_env()
    async with session_factory() as s:
        for name in ("u1", "u2", "vip", "victim", "other"):
            s.add(User(id=IDS[name], full_name=name.upper(), username=f"user_{name}", lang="uz"))
        s.add(User(id=IDS["adm"], full_name="Admin2", username="admin_two", lang="uz"))
        movie = Movie(code=1000, type="movie", title_uz="Kino", views=0)
        s.add(movie)
        await s.flush()
        s.add(VideoFile(movie_id=movie.id, lang="uz", storage_chat_id=STORAGE, message_id=5))
        await s.commit()
        await s.execute(update(User).where(User.id == IDS["vip"]).values(vip_until=datetime.now(timezone.utc) + timedelta(days=5)))
        await s.commit()

    # ================= REKLAMA
    print("--- reklama yaratish")
    await feed(msg_update(SUPER, "📣 Reklamalar"), "reklamalar bo'limi")
    await feed(msg_update(SUPER, "➕ Reklama qo'shish"), "reklama qo'shish", quiet=True)
    await feed(msg_update(SUPER, "Test reklama"), "nom")
    await feed(cb_update(SUPER, "adp:after_movie"), "joyi: kinodan keyin")
    await feed(msg_update(SUPER, "REKLAMA MATNI"), "post yuborildi")
    assert copies() and copies()[0]["chat_id"] == STORAGE, "reklama posti storage kanalga nusxalanmadi"
    await feed(msg_update(SUPER, "faqat-matn-url"), "tugma formati xato")
    assert any("belgisi yo'q" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "Kanalga o'tish | https://t.me/testkanal"), "tugma")
    await feed(cb_update(SUPER, "adl:all"), "til: hammasi")
    for value, label in (("2", "limit 2"), ("-", "muddatsiz"), ("-", "har safar"), ("-", "kunlik limit yo'q"), ("-", "og'irlik 1")):
        await feed(msg_update(SUPER, value), label, quiet=True)
    assert any("Tekshiring" in x for x in texts()), SENT
    await feed(cb_update(SUPER, "adsave:active"), "faol qilib saqlash")
    ad1 = await get(Ad, Ad.title == "Test reklama")
    assert ad1 and ad1.status == "active" and ad1.max_views == 2 and ad1.buttons == [{"text": "Kanalga o'tish", "url": "https://t.me/testkanal"}], ad1
    assert ad1.content_chat_id == STORAGE

    print("--- reklamani ko'rsatish")
    await feed(msg_update(IDS["u1"], "1000"), "u1: 1-kino (bepul) → reklama bor")
    ad_msgs = [d for d in copies() if d.get("from_chat_id") == STORAGE and d["message_id"] == ad1.content_message_id]
    assert ad_msgs, "kinodan keyin reklama kelmadi"
    markup = str(ad_msgs[0]["reply_markup"])
    assert f"/r/{ad1.id}/0/{IDS['u1']}?s=" in markup and "kino1.neonsoft.uz" in markup, markup
    assert (await get(Ad, Ad.id == ad1.id)).views == 1
    await feed(msg_update(IDS["u1"], "1000"), "u1: 2-kino → 2-ko'rsatish (limit tugaydi)", quiet=True)
    after = await get(Ad, Ad.id == ad1.id)
    assert after.views == 2 and after.status == "finished", after
    await feed(msg_update(IDS["u1"], "1000"), "u1: 3-kino → reklama yo'q")
    assert not [d for d in copies() if d["message_id"] == ad1.content_message_id], "tugagan reklama ko'rsatildi"

    # VIP reklamani ko'rmaydi
    await feed(cb_update(SUPER, f"adt:{ad1.id}"), "tugagan reklamani yoqishga urinish")
    assert any(n == "AnswerCallbackQuery" and "Limit" in d.get("text", "") for n, d in SENT), SENT
    await feed(cb_update(SUPER, f"adef:{ad1.id}:max_views"), "limitni oshirish", quiet=True)
    await feed(msg_update(SUPER, "50"), "limit = 50")
    assert (await get(Ad, Ad.id == ad1.id)).status == "paused", "limit oshirilgach 'to'xtatilgan' bo'lishi kerak"
    await feed(cb_update(SUPER, f"adt:{ad1.id}"), "qayta yoqildi", quiet=True)
    assert (await get(Ad, Ad.id == ad1.id)).status == "active"
    await feed(msg_update(IDS["vip"], "1000"), "VIP: reklama yo'q")
    assert not [d for d in copies() if d["message_id"] == ad1.content_message_id], "VIP reklama ko'rdi!"

    # redirect va bosishlarni hisoblash
    print("--- redirect")
    app = build_web_app(bot, dp, webhook=False)
    sig = ads_service.sign(ad1.id, 0, IDS["u1"])
    async with TestClient(TestServer(app)) as client:
        r = await client.get(f"/r/{ad1.id}/0/{IDS['u1']}?s={sig}", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "https://t.me/testkanal", (r.status, r.headers)
        bad = await client.get(f"/r/{ad1.id}/0/{IDS['u1']}?s=aaaa", allow_redirects=False)
        assert bad.status == 404, bad.status
        forged = await client.get(f"/r/{ad1.id}/0/{IDS['u2']}?s={sig}", allow_redirects=False)
        assert forged.status == 404, "boshqa foydalanuvchi uchun imzo o'tib ketdi"
        health = await client.get("/health")
        assert health.status == 200
    clicks = await get(AdClick, AdClick.ad_id == ad1.id)
    assert clicks and clicks.user_id == IDS["u1"]
    print("✅ redirect: 302, noto'g'ri/soxta imzo → 404, bosish yozildi")
    await feed(cb_update(SUPER, f"adst:{ad1.id}"), "statistika")
    st = " ".join(texts())
    assert "Bosishlar: <b>1</b>" in st and "CTR" in st, st

    # kino kartasida sponsor tugmasi va menyu reklamasi
    print("--- karta / menyu reklamasi")
    await feed(msg_update(SUPER, "➕ Reklama qo'shish"), "reklama qo'shish", quiet=True)
    await feed(msg_update(SUPER, "Sponsor"), "nom", quiet=True)
    await feed(cb_update(SUPER, "adp:card"), "joyi: karta")
    await feed(msg_update(SUPER, "-"), "kartada tugmasiz bo'lmaydi")
    assert any("kamida 1" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "Sponsor | https://example.com"), "tugma", quiet=True)
    await feed(cb_update(SUPER, "adl:uz"), "til", quiet=True)
    for value in ("-", "-", "-", "-", "-"):
        await feed(msg_update(SUPER, value), "...", quiet=True)
    await feed(cb_update(SUPER, "adsave:active"), "karta reklamasi saqlandi")
    await feed(msg_update(IDS["u2"], "1000"), "u2: kartada sponsor tugmasi")
    movie_msgs = [d for d in copies() if d["message_id"] == 5]          # kino videosi (kartasi sarlavhada)
    assert len(movie_msgs) == 1 and not [1 for n, _ in SENT if n in ("SendMessage", "SendPhoto")], SENT
    assert "example.com" not in str(movie_msgs[0]["reply_markup"]) and "/r/" in str(movie_msgs[0]["reply_markup"]), movie_msgs
    # VIP kartada ko'rmaydi
    await feed(msg_update(IDS["vip"], "1000"), "VIP: kartada tugma yo'q", quiet=True)
    vip_movie = [d for d in copies() if d["message_id"] == 5]
    assert len(vip_movie) == 1 and "reply_markup" not in vip_movie[0], vip_movie

    await feed(msg_update(SUPER, "➕ Reklama qo'shish"), "reklama qo'shish", quiet=True)
    await feed(msg_update(SUPER, "Menyu reklamasi"), "nom", quiet=True)
    await feed(cb_update(SUPER, "adp:menu"), "joyi: menyu", quiet=True)
    await feed(msg_update(SUPER, "MENYU REKLAMASI"), "post", quiet=True)
    await feed(msg_update(SUPER, "-"), "tugmasiz", quiet=True)
    await feed(cb_update(SUPER, "adl:all"), "til", quiet=True)
    for value in ("-", "-", "-", "-", "-"):
        await feed(msg_update(SUPER, value), "...", quiet=True)
    await feed(cb_update(SUPER, "adsave:active"), "menyu reklamasi saqlandi", quiet=True)
    await feed(msg_update(IDS["u2"], "/start"), "u2 /start → menyu reklamasi")
    assert len(copies()) == 1, SENT

    # chastota: har 2-imkoniyat; kuniga 1 marta
    print("--- chastota")
    async with session_factory() as s:
        await s.execute(update(Ad).values(status="paused"))
        s.add(Ad(title="every2", content_chat_id=STORAGE, content_message_id=777, placement="after_movie", status="active", freq_every_n=2))
        await s.commit()
    await redis.flushdb()
    shown = 0
    for _ in range(4):
        await feed(msg_update(IDS["u1"], "1000"), "kino", quiet=True)
        shown += len([d for d in copies() if d["message_id"] == 777])
    assert shown == 2, f"har 2-imkoniyatda: 4 tadan 2 ta kutilgan, {shown} ta"
    print("✅ har 2-imkoniyatda ko'rsatish: 4 tadan 2 ta")
    async with session_factory() as s:
        await s.execute(update(Ad).values(status="paused"))
        s.add(Ad(title="daily1", content_chat_id=STORAGE, content_message_id=888, placement="after_movie", status="active", freq_per_day=1))
        await s.commit()
    await redis.flushdb()
    shown = 0
    for _ in range(3):
        await feed(msg_update(IDS["u1"], "1000"), "kino", quiet=True)
        shown += len([d for d in copies() if d["message_id"] == 888])
    assert shown == 1, f"kuniga 1 marta: {shown} ta ko'rsatildi"
    print("✅ kuniga 1 marta limiti ishladi")
    async with session_factory() as s:
        daily = await s.scalar(select(Ad).where(Ad.title == "daily1"))
    await feed(cb_update(SUPER, f"add:{daily.id}:ok"), "reklamani o'chirish")
    assert await get(Ad, Ad.id == daily.id) is None

    # ================= FOYDALANUVCHILAR
    print("--- foydalanuvchilar")
    await feed(msg_update(SUPER, "👤 Foydalanuvchilar"), "bo'lim")
    await feed(msg_update(SUPER, "🔎 Foydalanuvchini topish"), "topish", quiet=True)
    await feed(msg_update(SUPER, "@USER_VICTIM"), "@username bo'yicha")
    assert any(f"{IDS['victim']}" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "🔎 Foydalanuvchini topish"), "topish", quiet=True)
    await feed(msg_update(SUPER, "999"), "mavjud emas")
    assert any("topilmadi" in x for x in texts())
    await feed(msg_update(SUPER, "🔎 Foydalanuvchini topish"), "topish", quiet=True)
    await feed(msg_update(SUPER, str(IDS["victim"])), "ID bo'yicha")
    await feed(cb_update(SUPER, f"uvd:{IDS['victim']}:7"), "VIP 7 kun")
    victim = await get(User, User.id == IDS["victim"])
    assert victim.vip_until and timedelta(days=6, hours=23) < victim.vip_until - datetime.now(timezone.utc) < timedelta(days=7, minutes=1)
    assert any(n == "SendMessage" and d["chat_id"] == IDS["victim"] and "admin tomonidan" in d["text"] for n, d in SENT), SENT
    await feed(cb_update(SUPER, f"uvd:{IDS['victim']}:life"), "umrbod VIP")
    assert (await get(User, User.id == IDS["victim"])).is_lifetime is True
    await feed(cb_update(SUPER, f"uvr:{IDS['victim']}"), "VIP olib tashlandi")
    v2 = await get(User, User.id == IDS["victim"])
    assert not v2.is_lifetime and v2.vip_until is None
    await feed(cb_update(SUPER, f"um:{IDS['victim']}"), "xabar yuborish", quiet=True)
    await feed(msg_update(SUPER, "Salom, bu admin!"), "xabar jo'natildi")
    assert any(d["chat_id"] == IDS["victim"] for d in copies()), SENT
    await feed(cb_update(SUPER, f"uh:{IDS['u1']}"), "tarix")
    assert any("Tarix" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "🏅 VIP foydalanuvchilar"), "VIP ro'yxat")
    assert any(f"{IDS['vip']}" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "🔎 Foydalanuvchini topish"), "topish", quiet=True)
    await feed(forward_user_update(SUPER, IDS["other"]), "forward orqali")
    assert any(f"{IDS['other']}" in x for x in texts()), SENT

    # forward'da akkaunt yashirin: tushunarli izoh, xabar matni esa username/ID deb o'qilmaydi
    await feed(msg_update(SUPER, "🔎 Foydalanuvchini topish"), "topish", quiet=True)
    for body in ("salom", "user_victim", str(IDS["victim"])):
        await feed(hidden_forward_update(SUPER, body), f"yashirin forward ({body})")
        assert any("akkauntini yashirgan" in x for x in texts()) and not any("Oxirgi faollik" in x for x in texts()), SENT
    await feed(pick_update(SUPER, IDS["other"], 1), "tanlash tugmasi → karta")
    assert any(f"{IDS['other']}" in x and "Oxirgi faollik" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "👤 Foydalanuvchilar"), "bo'lim", quiet=True)
    kb = [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["keyboard"]
    assert any((b.get("request_users") or {}).get("request_id") == 1 for row in kb for b in row), kb
    await feed(pick_update(SUPER, IDS["pick"], 1), "tanlandi, lekin botda yo'q")
    assert any("topilmadi" in x for x in texts()) and await get(User, User.id == IDS["pick"]) is None, SENT

    # ================= BAN
    print("--- ban")
    await feed(msg_update(SUPER, "🚫 Banlar"), "banlar bo'limi")
    await feed(cb_update(SUPER, f"bn:{IDS['victim']}"), "kartadan ban menyusi")
    await feed(cb_update(SUPER, f"bnd:{IDS['victim']}:1h"), "muddat: 1 soat")
    await feed(msg_update(SUPER, "Spam tarqatdi"), "sabab")
    ban = await get(Ban, Ban.user_id == IDS["victim"], Ban.is_active.is_(True))
    assert ban and ban.reason == "Spam tarqatdi" and ban.banned_by == SUPER, ban
    assert timedelta(minutes=59) < ban.expires_at - datetime.now(timezone.utc) < timedelta(minutes=61)
    await feed(msg_update(IDS["victim"], "salom"), "banlangan foydalanuvchi yozdi")
    assert any("bloklangansiz" in x and "Spam tarqatdi" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "📋 Banlar ro'yxati"), "banlar ro'yxati")
    assert any(f"{IDS['victim']}" in x for x in texts())
    await feed(cb_update(SUPER, f"ubl:{IDS['victim']}:0"), "ro'yxatdan unban")
    assert await get(Ban, Ban.user_id == IDS["victim"], Ban.is_active.is_(True)) is None
    await feed(msg_update(IDS["victim"], "1000"), "unban: botdan foydalana oladi")
    assert copies(), SENT

    # muddati tugagan ban o'zi ochiladi
    async with session_factory() as s:
        s.add(Ban(user_id=IDS["other"], reason="eski", expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        await s.commit()
    await feed(msg_update(IDS["other"], "1000"), "muddati o'tgan ban")
    assert copies() and not any("bloklangansiz" in x for x in texts()), SENT
    assert await get(Ban, Ban.user_id == IDS["other"], Ban.is_active.is_(True)) is None

    # ban qo'shish (ID bo'yicha, noma'lum foydalanuvchi) va admin himoyasi
    await feed(msg_update(SUPER, "🚫 Ban qo'shish"), "ban qo'shish", quiet=True)
    await feed(msg_update(SUPER, str(IDS["stub"])), "noma'lum ID (stub yaratiladi)")
    await feed(cb_update(SUPER, f"bnd:{IDS['stub']}:perm"), "doimiy", quiet=True)
    await feed(msg_update(SUPER, "-"), "sababsiz")
    b = await get(Ban, Ban.user_id == IDS["stub"], Ban.is_active.is_(True))
    assert b and b.expires_at is None and b.reason is None, b
    await feed(msg_update(SUPER, "🚫 Ban qo'shish"), "ban qo'shish", quiet=True)
    await feed(msg_update(SUPER, str(SUPER)), "superuserni banlash")
    assert any("Adminni ban qilib bo'lmaydi" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "/cancel"), "bekor", quiet=True)

    await feed(pick_update(SUPER, IDS["fwd"], 3), "ban: tanlash tugmasi")
    assert any("qancha muddatga" in x and f"{IDS['fwd']}" in x for x in texts()), SENT
    await feed(pick_update(SUPER, SUPER, 3), "ban: superuser tanlandi")
    assert any("Adminni ban qilib bo'lmaydi" in x for x in texts()), SENT

    # ommaviy ban
    await feed(msg_update(SUPER, "🚫 Ommaviy ban"), "ommaviy ban", quiet=True)
    await feed(msg_update(SUPER, f"{IDS['u1']}, {IDS['u2']}\n{SUPER}\n555000999111"), "IDlar")
    await feed(msg_update(SUPER, "Reklama spami"), "sabab")
    assert any("Banlandi: <b>3</b>" in x and "O'tkazib yuborildi (adminlar): <b>1</b>" in x for x in texts()), SENT
    assert await get(Ban, Ban.user_id == 555000999111, Ban.is_active.is_(True)) is not None
    await feed(msg_update(IDS["u1"], "1000"), "ommaviy banlangan")
    assert any("bloklangansiz" in x for x in texts()), SENT

    # ================= ADMINLAR VA RUXSATLAR
    print("--- adminlar")
    await feed(msg_update(SUPER, "👮 Adminlar"), "adminlar bo'limi")
    await feed(msg_update(SUPER, "➕ Admin qo'shish"), "admin qo'shish", quiet=True)
    await feed(msg_update(SUPER, str(IDS["adm"])), "admin qo'shildi")
    assert await get(Admin, Admin.id == IDS["adm"]) is not None
    assert any(n == "SendMessage" and d["chat_id"] == IDS["adm"] and "admin qilindingiz" in d["text"] for n, d in SENT), SENT

    # yashirin forward bilan begona odam admin bo'lib qolmasin; tanlash tugmasi bilan qo'shiladi
    await feed(msg_update(SUPER, "➕ Admin qo'shish"), "admin qo'shish", quiet=True)
    await feed(hidden_forward_update(SUPER, "user_victim"), "admin: yashirin forward")
    assert any("akkauntini yashirgan" in x for x in texts()) and await get(Admin, Admin.id == IDS["victim"]) is None, SENT
    await feed(pick_update(SUPER, IDS["pick"], 2), "admin: tanlash tugmasi")
    picked = await get(User, User.id == IDS["pick"])
    assert await get(Admin, Admin.id == IDS["pick"]) and picked.username == "tanlangan_u" and picked.full_name == "Tanlangan", SENT
    await feed(pick_update(IDS["adm"], IDS["other"], 2), "oddiy admin tanlash yubordi", quiet=True)
    assert await get(Admin, Admin.id == IDS["other"]) is None, "oddiy admin admin qo'shib yubordi!"

    # ruxsatsiz admin: faqat «foydalanuvchi menyusi» tugmasi
    await feed(msg_update(IDS["adm"], "/admin"), "yangi admin /admin (ruxsatsiz)")
    kb = [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["keyboard"]
    assert sum(len(r) for r in kb) == 1, kb
    await feed(msg_update(IDS["adm"], "🎬 Kinolar"), "ruxsatsiz: Kinolar")
    assert any("ruxsat yo'q" in x for x in texts()), SENT
    await feed(msg_update(IDS["adm"], "👮 Adminlar"), "oddiy admin: Adminlar bo'limi")
    assert any("ruxsat yo'q" in x for x in texts()), SENT

    # ruxsat berish
    await feed(cb_update(SUPER, f"axp:{IDS['adm']}:movies"), "movies ruxsati")
    await feed(cb_update(SUPER, f"axp:{IDS['adm']}:ban"), "ban ruxsati")
    await feed(msg_update(IDS["adm"], "/admin"), "admin menyusi (movies, ban)")
    labels = [b["text"] for r in [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["keyboard"] for b in r]
    assert "🎬 Kinolar" in labels and "🚫 Banlar" in labels and "📢 Kanallar" not in labels and "👮 Adminlar" not in labels, labels
    await feed(msg_update(IDS["adm"], "🎬 Kinolar"), "movies bo'limi ochiladi")
    assert any("Kinolar bo'limi" in x for x in texts()), SENT
    await feed(msg_update(IDS["adm"], "📢 Kanallar"), "channels: ruxsat yo'q")
    assert any("ruxsat yo'q" in x for x in texts()), SENT
    await feed(msg_update(IDS["adm"], "🚫 Banlar"), "ban bo'limi ochiladi")
    assert any("Faol banlar" in x for x in texts()), SENT

    # admin ban qilolmaydi: boshqa adminni, lekin oddiy foydalanuvchini qila oladi
    await feed(cb_update(IDS["adm"], f"bn:{SUPER}"), "admin superuserni banlamoqchi")
    assert any(n == "AnswerCallbackQuery" and "Adminni" in d.get("text", "") for n, d in SENT), SENT

    # ruxsatni olib tashlash va adminlikdan olish
    await feed(cb_update(SUPER, f"axp:{IDS['adm']}:movies"), "movies ruxsati olib tashlandi", quiet=True)
    await feed(msg_update(IDS["adm"], "🎬 Kinolar"), "movies endi yo'q")
    assert any("ruxsat yo'q" in x for x in texts()), SENT
    await feed(cb_update(SUPER, f"axpa:{IDS['adm']}"), "hammasi")
    perms = (await session_get_perms(IDS["adm"]))
    assert len(perms) == 13, perms
    await feed(cb_update(SUPER, f"axpn:{IDS['adm']}"), "hech biri")
    assert not await session_get_perms(IDS["adm"])
    # oddiy admin superuser callbackini bosa olmaydi
    await feed(cb_update(IDS["adm"], f"axp:{IDS['adm']}:movies"), "admin o'ziga ruxsat bermoqchi", quiet=True)
    assert not await session_get_perms(IDS["adm"]), "admin o'ziga ruxsat berib oldi!"
    await feed(cb_update(SUPER, f"axr:{IDS['adm']}:ok"), "adminlikdan olindi")
    assert await get(Admin, Admin.id == IDS["adm"]) is None
    await feed(msg_update(IDS["adm"], "/admin"), "eski admin /admin")
    assert not any("Admin panel" in x for x in texts()), SENT

    actions = {a for (a,) in await rows(AuditLog.action)}
    for needed in ("ad.create", "user.vip_give", "user.ban", "user.unban", "user.mass_ban", "admin.add", "admin.permission", "admin.remove"):
        assert needed in actions, f"audit logda {needed} yo'q: {actions}"
    print("✅ audit log: barcha amallar yozilgan")

    await cleanup()
    await redis.flushdb()
    print("\nHAMMASI OK")


async def session_get_perms(admin_id: int) -> list[str]:
    async with session_factory() as s:
        return list((await s.scalars(select(AdminPermission.permission).where(AdminPermission.admin_id == admin_id))).all())


async def rows(column):
    async with session_factory() as s:
        return (await s.execute(select(column).distinct())).all()


if __name__ == "__main__":
    asyncio.run(main())
