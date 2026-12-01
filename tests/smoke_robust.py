"""Mustahkamlik testi: HTML belgilar, guruh chatlari, kanal hodisalari, bir vaqtda kelgan update'lar,
yo'qolgan video haqida xabar, salomlashuv matnini tekshirish.

    docker compose run --rm --no-deps -e THROTTLE_LIMIT=3 -v "$PWD/tests:/app/tests" bot python -m tests.smoke_robust
"""
import asyncio
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import CallbackQuery, Chat, Message, Update, User as TgUser
from redis.asyncio import Redis
from sqlalchemy import delete, func, select

from app.config import settings
from app.db.models import (
    Admin, AdminPermission, Ban, Episode, JoinRequest, Movie, RequiredChannel, Season, Setting, StorageChannel, User,
    VideoFile,
)
from app.db.session import session_factory
from app.main import build_dispatcher
from app.middlewares.serial import PerUserSerialMiddleware
from app.utils.text import tg_len
from tests import smoke
from tests.smoke import FAKE_CHATS, FAKE_SOURCE_GONE, SENT, FakeSession, cb_update, html_problem, msg_update, video_update
from tests.smoke_channels import join_request_update

SUPER = next(iter(settings.superusers))
BASE = 777100000
EVIL = "<Ali & Vali>"
STORAGE = -1007770000001
GROUP = -1007770000099
REQ_CHANNEL = -1007770000050


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def named_update(uid: int, text: str, first_name: str) -> Update:
    smoke._mid += 1
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name=first_name), text=text,
            entities=[{"type": "bot_command", "offset": 0, "length": 6}] if text.startswith("/start") else None,
        ),
    )


def group_message(uid: int, text: str) -> Update:
    smoke._mid += 1
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=datetime.now(timezone.utc), chat=Chat(id=GROUP, type="supergroup", title="Guruh"),
            from_user=TgUser(id=uid, is_bot=False, first_name="G"), text=text,
        ),
    )


def group_callback(uid: int, data: str) -> Update:
    smoke._mid += 1
    return Update(
        update_id=smoke._mid,
        callback_query=CallbackQuery(
            id=str(smoke._mid), from_user=TgUser(id=uid, is_bot=False, first_name="G"), chat_instance="g", data=data,
            message=Message(message_id=smoke._mid, date=datetime.now(timezone.utc),
                            chat=Chat(id=GROUP, type="supergroup", title="Guruh"), text="chek"),
        ),
    )


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())
    ids = {n: BASE + i for i, n in enumerate(["evil", "u2", "grp", "join", "fresh", "adm", "u3", "u4", "banned", "w"])}

    async def feed(update_obj, label, quiet=False):
        await asyncio.sleep(0.4)  # test THROTTLE_LIMIT=3 bilan: oddiy qadamlar soniyasiga 3 tadan oshmasin
        SENT.clear()
        await dp.feed_update(bot, update_obj)
        if not quiet:
            print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:34]) for n, d in SENT]}")

    async def count(model, *where):
        async with session_factory() as s:
            return await s.scalar(select(func.count()).select_from(model).where(*where))

    async def cleanup():
        async with session_factory() as s:
            for model in (VideoFile, Episode, Season, Movie, JoinRequest, RequiredChannel, StorageChannel, Ban,
                          AdminPermission, Admin):
                await s.execute(delete(model))
            await s.execute(delete(Setting).where(Setting.key.in_(["maintenance", "text_welcome_uz"])))
            await s.execute(delete(User).where(User.id.in_(list(ids.values()) + [SUPER])))
            await s.commit()

    await cleanup()

    # ================= 0) tekshiruvchining o'zi ishlayaptimi
    assert html_problem("Tom & Jerry") and html_problem("<script>x</script>") and html_problem("<b>ochiq")
    assert html_problem("<b>Tom &amp; Jerry</b> &lt;3") is None
    print("✅ HTML tekshiruvchi: yomon HTML ni ushlaydi, to'g'risini o'tkazadi")

    # ================= 1) HTML belgilar
    print("--- HTML belgilar (ism/nomlarda < > &)")
    await feed(named_update(ids["evil"], "/start", EVIL), "yomon ismli foydalanuvchi /start")
    await feed(cb_update(ids["evil"], "lang:uz"), "til tanlandi", quiet=True)
    await feed(named_update(ids["evil"], "/start", EVIL), "qayta /start → salomlashuv (ism escape qilinadi)")
    assert any("&lt;Ali &amp; Vali&gt;" in x for x in texts()), SENT

    async with session_factory() as s:
        s.add(StorageChannel(chat_id=STORAGE, title="Kino & <Arxiv>", is_default=True))
        m = Movie(code=4321, type="movie", title_uz="Tom & Jerry <3", genres="Drama & Komediya", duration="<2s>",
                  desc_uz="Tavsif <script>alert(1)</script> & yana. " * 60, views=0)
        s.add(m)
        await s.flush()
        s.add(VideoFile(movie_id=m.id, lang="uz", storage_chat_id=STORAGE, message_id=11))
        sr = Movie(code=4322, type="series", title_uz="Serial & <Yangi>", views=0)
        s.add(sr)
        await s.flush()
        season = Season(movie_id=sr.id, number=1)
        s.add(season)
        await s.flush()
        ep = Episode(season_id=season.id, number=1)
        s.add(ep)
        await s.flush()
        s.add(VideoFile(episode_id=ep.id, lang="uz", storage_chat_id=STORAGE, message_id=12))
        vip_movie = Movie(code=4323, type="movie", title_uz="VIP & <maxfiy>", vip_only=True, views=0)
        s.add(vip_movie)
        await s.commit()
        movie_id, ep_id = m.id, ep.id

    await feed(msg_update(ids["evil"], "4321"), "kino: nom/janr/tavsifda < & bor")
    cap = [d for n, d in SENT if n == "CopyMessage"][0]["caption"]
    assert "Tom &amp; Jerry &lt;3" in cap and "&lt;script&gt;" in cap and 900 <= tg_len(cap) <= 1024, (tg_len(cap), cap)
    print(f"   sarlavha {tg_len(cap)}/1024 belgi: tavsif to'liq sig'guncha qisqartirildi, HTML buzilmadi")
    await feed(msg_update(ids["evil"], "4322"), "serial: nomida < &")
    await feed(cb_update(ids["evil"], f"ep:{ep_id}"), "serial qismi")
    await feed(msg_update(ids["evil"], "4323"), "VIP kino qulfi")
    await feed(msg_update(SUPER, "/start"), "superuser", quiet=True)
    await feed(cb_update(SUPER, "lang:uz"), "superuser til", quiet=True)
    await feed(cb_update(SUPER, f"am:{movie_id}:card"), "admin: kino kartasi")
    await feed(named_update(ids["evil"], "salom", EVIL), "ism yana yomon (bot ismni har xabarda yangilaydi)", quiet=True)
    await feed(msg_update(SUPER, "👤 Foydalanuvchilar"), "admin: foydalanuvchilar", quiet=True)
    await feed(msg_update(SUPER, "🔎 Foydalanuvchini topish"), "topish", quiet=True)
    await feed(msg_update(SUPER, str(ids["evil"])), "admin: yomon ismli foydalanuvchi kartasi")
    assert any("&lt;Ali &amp; Vali&gt;" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "🎬 Kinolar"), "kinolar", quiet=True)
    await feed(msg_update(SUPER, "🗄 Storage kanallar"), "admin: storage ro'yxati (kanal nomida < &)")
    assert any("Kino &amp; &lt;Arxiv&gt;" in x for x in texts()), SENT
    print("✅ hamma joyda < > & to'g'ri escape qilindi (xabarlar Telegram'da yiqilmaydi)")

    # ================= 2) guruh chatlari
    print("--- guruh chatlari")
    await feed(group_message(ids["grp"], "salom hammaga"), "guruhdagi oddiy xabar")
    assert not [1 for n, _ in SENT if n == "SendMessage"], "bot guruhdagi xabarga javob berdi!"
    await feed(group_message(ids["grp"], "1234"), "guruhda raqam")
    await feed(group_message(SUPER, "/admin"), "guruhda /admin")
    assert not [1 for n, _ in SENT if n == "SendMessage"], SENT
    assert await count(User, User.id == ids["grp"]) == 0, "guruh a'zosi foydalanuvchi bo'lib yozildi"
    await feed(group_callback(ids["grp"], "pa:999"), "guruhda begona odam chek tugmasini bosdi")
    assert any(n == "AnswerCallbackQuery" and d.get("show_alert") for n, d in SENT), SENT
    assert await count(User, User.id == ids["grp"]) == 0
    print("✅ guruhda bot jim, a'zolar bazaga yozilmaydi; chek tugmalari ishlayveradi")

    # ================= 3) kanal hodisalari
    print("--- kanal hodisalari")
    async with session_factory() as s:
        s.add(RequiredChannel(chat_id=REQ_CHANNEL, title="Z", kind="join_request", invite_link="https://t.me/+x"))
        s.add(Setting(key="maintenance", value="1"))
        s.add(User(id=ids["banned"], full_name="B"))
        await s.flush()
        s.add(Ban(user_id=ids["banned"], reason="t"))
        await s.commit()
    await feed(join_request_update(ids["join"], REQ_CHANNEL), "texnik rejimda zayavka (botga hech yozmagan odam)")
    assert await count(JoinRequest, JoinRequest.user_id == ids["join"]) == 1, "texnik rejimda zayavka yo'qoldi"
    assert await count(User, User.id == ids["join"]) == 0, "zayavka yuborgan begona odam foydalanuvchi bo'lib yozildi"
    await feed(join_request_update(ids["banned"], REQ_CHANNEL), "banlangan odamning zayavkasi")
    assert not [1 for n, _ in SENT if n == "SendMessage"], "banlangan odamga zayavka paytida xabar ketdi"
    async with session_factory() as s:
        await s.execute(delete(Setting).where(Setting.key == "maintenance"))
        await s.execute(delete(RequiredChannel))
        await s.commit()
    print("✅ zayavkalar texnik rejimda ham yoziladi, begonalar bazaga tushmaydi, banlanganga xabar ketmaydi")

    # ================= 4) bir vaqtda kelgan update'lar
    print("--- bir vaqtda kelgan update'lar")
    SENT.clear()
    await asyncio.gather(*(dp.feed_update(bot, msg_update(ids["fresh"], t)) for t in ("/start", "salom")))
    assert await count(User, User.id == ids["fresh"]) == 1
    assert not any("Xatolik" in x for x in texts()), "yangi foydalanuvchining 2 ta xabari xato berdi"
    print("✅ yangi foydalanuvchining bir vaqtdagi 2 ta xabari xatosiz (bitta yozuv)")

    # Qiyoslash uchun: navbatsiz (eski) dispatcherda xuddi shu holat xato beradimi?
    manager = dp.update.outer_middleware
    serial = next(m for m in manager._middlewares if isinstance(m, PerUserSerialMiddleware))
    position = manager._middlewares.index(serial)
    manager._middlewares.remove(serial)          # vaqtincha navbatsiz (eski holat)
    SENT.clear()
    try:
        await asyncio.gather(*(dp.feed_update(bot, msg_update(ids["u4"], t)) for t in ("/start", "salom")))
    finally:
        manager._middlewares.insert(position, serial)
    raced = any("Xatolik" in x for x in texts())
    print(f"   (qiyos: navbatsiz eski usulda xato {'TAKRORLANDI — tuzatish kerakli edi' if raced else 'bu safar chiqmadi'})")

    # Admin (bazadagi, superuser emas) albom qilib 6 ta qismni birdan yuboradi; THROTTLE_LIMIT=3
    async with session_factory() as s:
        s.add(Admin(id=ids["adm"]))
        await s.flush()
        s.add(AdminPermission(admin_id=ids["adm"], permission="movies"))
        await s.commit()
    await feed(msg_update(ids["adm"], "/admin"), "admin /admin (throttling uchun admin belgilanadi)", quiet=True)
    await feed(cb_update(ids["adm"], f"ase:{season.id}"), "qism qo'shish rejimi", quiet=True)
    SENT.clear()
    await asyncio.gather(*(dp.feed_update(bot, video_update(ids["adm"])) for _ in range(6)))
    async with session_factory() as s:
        numbers = sorted((await s.scalars(select(Episode.number).where(Episode.season_id == season.id))).all())
        with_video = await s.scalar(
            select(func.count(VideoFile.id)).join(Episode, Episode.id == VideoFile.episode_id).where(Episode.season_id == season.id)
        )
    assert numbers == [1, 2, 3, 4, 5, 6, 7], f"qism raqamlari: {numbers}"
    assert with_video == 7, with_video
    print(f"✅ albomdagi 6 ta qism: raqamlar {numbers[1:]} (to'qnashuvsiz), throttling admin videolarini tashlamadi")

    # Oddiy foydalanuvchiga throttling ishlayveradi
    SENT.clear()
    await asyncio.gather(*(dp.feed_update(bot, msg_update(ids["u3"], f"x{i}")) for i in range(8)))
    answered = len([1 for n, _ in SENT if n == "SendMessage"])
    assert answered <= 4, answered
    print(f"✅ oddiy foydalanuvchi 8 ta xabar: {answered} tasiga javob (throttling ishlayapti)")

    # ================= 5) video yo'qolsa superuserga xabar
    print("--- yo'qolgan video")
    FAKE_SOURCE_GONE.add(STORAGE)
    await feed(msg_update(ids["u2"], "4321"), "storage'dagi post yo'q")
    assert any(d.get("chat_id") == ids["u2"] and "mavjud emas" in d.get("text", "") for n, d in SENT), SENT
    alerts = [d for n, d in SENT if n == "SendMessage" and d["chat_id"] == SUPER and "yuborilmadi" in d["text"]]
    assert alerts and "kod 4321" in alerts[0]["text"], SENT
    await feed(msg_update(ids["u2"], "4321"), "yana so'rov — superuserga takror xabar yo'q")
    assert not [1 for n, d in SENT if n == "SendMessage" and d["chat_id"] == SUPER], SENT
    FAKE_SOURCE_GONE.discard(STORAGE)
    print("✅ video yuborilmasa superuserga bir marta xabar boradi")

    # ================= 6) salomlashuv matni: noto'g'ri HTML saqlanmaydi
    print("--- salomlashuv matni")
    await feed(msg_update(SUPER, "🛠 Bot sozlamalari"), "bot sozlamalari", quiet=True)
    await feed(cb_update(SUPER, "sge:text_welcome_uz"), "salomlashuv", quiet=True)
    smoke.EXPECT_BAD_HTML = True
    await feed(msg_update(SUPER, "Salom <b>{name}"), "yopilmagan teg")
    smoke.EXPECT_BAD_HTML = False
    assert any("qabul qilmadi" in x for x in texts()), SENT
    async with session_factory() as s:
        assert await s.get(Setting, "text_welcome_uz") is None, "noto'g'ri HTML saqlanib qoldi — /start hammaga yiqilardi"
    await feed(msg_update(SUPER, "<b>Xush kelibsiz</b>, {name}!"), "to'g'ri HTML")
    await feed(named_update(ids["w"], "/start", EVIL), "yangi foydalanuvchi", quiet=True)
    await feed(cb_update(ids["w"], "lang:uz"), "til tanlandi", quiet=True)
    await feed(named_update(ids["w"], "/start", EVIL), "maxsus salomlashuv + yomon ism")
    assert any("<b>Xush kelibsiz</b>, &lt;Ali &amp; Vali&gt;!" in x for x in texts()), SENT
    print("✅ noto'g'ri HTML li salomlashuv saqlanmaydi; to'g'risida ism escape qilinadi")

    await cleanup()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
