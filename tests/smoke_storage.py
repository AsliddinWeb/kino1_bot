"""Storage kanallar testi: bir nechta kanal, asosiy kanal, zaxiraga o'tish, forward, avtomatik taklif.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_storage
"""
import asyncio
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import Chat, Message, MessageOriginChannel, Update, User as TgUser, Video
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db.models import Movie, StorageChannel, User, VideoFile
from app.db.session import session_factory
from app.main import build_dispatcher
from app.services import storage
from tests import smoke
from tests.smoke import (
    FAKE_BOT_NOT_ADMIN, FAKE_CHATS, FAKE_COPY_FAIL, SENT, FakeSession, cb_update, msg_update,
)

SUPER = next(iter(settings.superusers))
A = settings.storage_channels[0]                      # .env dagi boshlang'ich kanal
B, C, D, Z = (-1002000000000 - i for i in (2, 3, 4, 9))   # B: qo'shiladi; C: bot admin emas; D: taklif; Z: begona
USER = 666000555


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


def video_update(uid: int, forward_from: int | None = None, origin_msg: int = 7) -> Update:
    smoke._mid += 1
    now = datetime.now(timezone.utc)
    origin = (
        MessageOriginChannel(type="channel", date=now, chat=Chat(id=forward_from, type="channel", title="X"), message_id=origin_msg)
        if forward_from else None
    )
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=now, chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name="Admin"),
            video=Video(file_id=f"v{smoke._mid}", file_unique_id=f"uq{smoke._mid}", width=1280, height=720, duration=1),
            forward_origin=origin,
        ),
    )


def bot_status_update(chat_id: int, title: str, by: int, old: str, new: str) -> Update:
    """Botning kanaldagi holati o'zgargani haqidagi update (to'liq lug'at orqali, aiogram o'zi tekshiradi)."""
    smoke._mid += 1
    bot_user = {"id": 1, "is_bot": True, "first_name": "Kino", "username": "kinotestbot"}
    admin_rights = {k: True for k in (
        "can_be_edited", "is_anonymous", "can_manage_chat", "can_delete_messages", "can_manage_video_chats",
        "can_restrict_members", "can_promote_members", "can_change_info", "can_invite_users", "can_post_stories",
        "can_edit_stories", "can_delete_stories", "can_send_welcome_messages", "can_post_messages", "can_edit_messages",
    )}

    def member(status):
        return {"status": "administrator", "user": bot_user, **admin_rights} if status == "administrator" else {"status": "left", "user": bot_user}

    return Update.model_validate({
        "update_id": smoke._mid,
        "my_chat_member": {
            "chat": {"id": chat_id, "type": "channel", "title": title},
            "from": {"id": by, "is_bot": False, "first_name": "Adder"},
            "date": int(datetime.now(timezone.utc).timestamp()),
            "old_chat_member": member(old), "new_chat_member": member(new),
        },
    })


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    FAKE_CHATS.update({
        A: Chat(id=A, type="channel", title="Asosiy A"), B: Chat(id=B, type="channel", title="Ikkinchi B"),
        C: Chat(id=C, type="channel", title="Adminsiz C"), D: Chat(id=D, type="channel", title="Yangi D"),
        Z: Chat(id=Z, type="channel", title="Begona Z"),
    })
    FAKE_BOT_NOT_ADMIN.add(C)

    async def feed(update_obj, label, quiet=False):
        SENT.clear()
        await dp.feed_update(bot, update_obj)
        if not quiet:
            print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:36]) for n, d in SENT]}")

    async def channels():
        async with session_factory() as s:
            return {c.chat_id: c for c in await storage.list_channels(s)}

    async def last_video():
        async with session_factory() as s:
            return await s.scalar(select(VideoFile).order_by(VideoFile.id.desc()).limit(1))

    async with session_factory() as s:
        await s.execute(delete(VideoFile))
        await s.execute(delete(Movie))
        await s.execute(delete(StorageChannel))
        await s.execute(delete(User).where(User.id == USER))
        movie = Movie(code=1000, type="movie", title_uz="Kino", views=0)
        s.add(movie)
        await s.commit()
        movie_id = movie.id

    # ================= .env dan boshlang'ich ro'yxat
    print("--- boshlang'ich ro'yxat")
    assert await storage.seed_from_env(bot) == 1   # production'dagidek: bot kanal nomini Telegramdan oladi
    assert await storage.seed_from_env(bot) == 0, "seed takrorlanganda dublikat yaratdi"
    ch = await channels()
    assert list(ch) == [A] and ch[A].is_default and ch[A].is_active, ch
    print("✅ .env dagi kanal jadvalga yozildi, asosiy qilindi; takror seed hech narsa qo'shmadi")

    # ================= ADMIN: ro'yxat va qo'shish
    print("--- admin paneli")
    await feed(msg_update(SUPER, "🎬 Kinolar"), "kinolar bo'limi", quiet=True)
    labels = [b["text"] for r in [d for n, d in SENT if n == "SendMessage"][-1]["reply_markup"]["keyboard"] for b in r]
    assert "🗄 Storage kanallar" in labels, labels
    await feed(msg_update(SUPER, "🗄 Storage kanallar"), "storage kanallar ro'yxati")
    assert any("⭐ Asosiy A" in x for x in texts()), SENT
    await feed(cb_update(SUPER, "scadd"), "qo'shish", quiet=True)
    await feed(msg_update(SUPER, str(C)), "bot admin emas bo'lgan kanal")
    assert any("admin" in x and "Adminsiz C" in x for x in texts()), SENT
    assert C not in await channels()
    await feed(msg_update(SUPER, "-1009999999999"), "mavjud bo'lmagan kanal")
    assert any("topilmadi" in x for x in texts()), SENT
    await feed(msg_update(SUPER, str(B)), "B kanal qo'shildi")
    ch = await channels()
    assert set(ch) == {A, B} and ch[A].is_default and not ch[B].is_default, ch
    await feed(cb_update(SUPER, "scadd"), "qo'shish", quiet=True)
    await feed(msg_update(SUPER, str(B)), "B ni qayta qo'shish (dublikat bo'lmasligi kerak)", quiet=True)
    assert len(await channels()) == 2

    # ================= VIDEO JOYLASH
    print("--- video joylash")
    async def upload(label, fwd=None, origin_msg=7):
        await feed(cb_update(SUPER, f"am:{movie_id}:var"), "variant", quiet=True)
        await feed(cb_update(SUPER, "avl:uz"), "til", quiet=True)
        await feed(video_update(SUPER, fwd, origin_msg), label)
        return await last_video()

    v = await upload("video → asosiy kanal A")
    assert v.storage_chat_id == A and copies()[0]["chat_id"] == A, (v, SENT)

    await feed(cb_update(SUPER, f"scd:{ch[B].id}"), "B ni asosiy qildik")
    assert (await channels())[B].is_default and not (await channels())[A].is_default
    v = await upload("video → endi asosiy kanal B")
    assert v.storage_chat_id == B and copies()[0]["chat_id"] == B, v

    FAKE_COPY_FAIL.add(B)
    v = await upload("asosiy B ishlamayapti → zaxira A ga o'tadi")
    assert v.storage_chat_id == A, v
    FAKE_COPY_FAIL.add(A)
    await upload("ikkalasi ham ishlamayapti")
    assert any("Hech bir storage kanalga" in x and "Ikkinchi B" in x and "Asosiy A" in x for x in texts()), SENT
    FAKE_COPY_FAIL.clear()
    print("✅ asosiy kanal ishlamasa zaxiraga o'tadi; hammasi ishlamasa aniq xato ko'rsatiladi")

    # forward: storage kanaldan — qayta ko'chirilmaydi; begona kanaldan — asosiy kanalga ko'chiriladi
    v = await upload("A kanaldan forward (to'g'ridan-to'g'ri bog'lanadi)", fwd=A, origin_msg=555)
    assert (v.storage_chat_id, v.message_id) == (A, 555) and not copies(), (v, SENT)
    v = await upload("B kanaldan forward (boshqa storage kanal ham taniladi)", fwd=B, origin_msg=777)
    assert (v.storage_chat_id, v.message_id) == (B, 777) and not copies(), (v, SENT)
    v = await upload("begona Z kanaldan forward → asosiy kanalga ko'chiriladi", fwd=Z, origin_msg=9)
    assert v.storage_chat_id == B and copies() and copies()[0]["chat_id"] == B, (v, SENT)

    # ================= TO'XTATISH / TEKSHIRISH / O'CHIRISH
    print("--- boshqarish")
    ch = await channels()
    await feed(cb_update(SUPER, f"scx:{ch[B].id}"), "asosiy B ni to'xtatish")
    ch = await channels()
    assert not ch[B].is_active and not ch[B].is_default and ch[A].is_default, "asosiy kanal avtomatik A ga o'tmadi"
    v = await upload("B to'xtatilgan: undan forward qilsak ham ko'chiriladi", fwd=B, origin_msg=888)
    assert v.storage_chat_id == A and copies(), (v, SENT)
    await feed(cb_update(SUPER, f"scx:{ch[B].id}"), "B ni qayta yoqish", quiet=True)

    await feed(cb_update(SUPER, f"sct:{ch[A].id}"), "tekshirish: ishlayapti")
    assert any(n == "AnswerCallbackQuery" and "✅" in d.get("text", "") for n, d in SENT), SENT
    FAKE_BOT_NOT_ADMIN.add(A)
    await feed(cb_update(SUPER, f"sct:{ch[A].id}"), "tekshirish: bot admin emas")
    assert any(n == "AnswerCallbackQuery" and "❌" in d.get("text", "") for n, d in SENT), SENT
    FAKE_BOT_NOT_ADMIN.discard(A)

    # o'chirilgan kanaldagi video baribir yetkaziladi: avval B kanalda haqiqiy video turgan holat yaratamiz
    async with session_factory() as s:
        s.add(User(id=USER, full_name="U", lang="uz"))
        mv = Movie(code=2000, type="movie", title_uz="B dagi kino", views=0)
        s.add(mv)
        await s.flush()
        s.add(VideoFile(movie_id=mv.id, lang="uz", storage_chat_id=B, message_id=123))
        await s.commit()
    async with session_factory() as s:
        n_in_b = len((await s.scalars(select(VideoFile).where(VideoFile.storage_chat_id == B))).all())
    assert n_in_b == 1, n_in_b
    await feed(cb_update(SUPER, f"scr:{ch[B].id}"), "B ni o'chirish (tasdiq so'raladi)")
    assert any(f"{n_in_b}</b> ta video" in x for x in texts()), (n_in_b, SENT)
    await feed(cb_update(SUPER, f"scr:{ch[B].id}:ok"), "B o'chirildi", quiet=True)
    assert B not in await channels()
    await feed(msg_update(USER, "2000"), "o'chirilgan kanaldagi video foydalanuvchiga yetadi")
    sent = [d for d in copies() if d.get("from_chat_id") == B and d["message_id"] == 123]
    assert sent and sent[0]["chat_id"] == USER, SENT
    print("✅ ro'yxatdan o'chirilgan kanaldagi video ham yuboriladi (video o'z kanalini eslab turadi)")

    # ================= AVTOMATIK TAKLIF
    print("--- bot kanalga admin bo'lganda")
    await feed(bot_status_update(D, "Yangi D", by=SUPER, old="left", new="administrator"), "admin botni D ga admin qildi")
    prompt = [d for n, d in SENT if n == "SendMessage" and d["chat_id"] == SUPER]
    assert prompt and f"sca:{D}" in str(prompt[0]["reply_markup"]), SENT
    await feed(bot_status_update(D, "Yangi D", by=USER, old="left", new="administrator"), "begona odam botni qo'shdi → jim")
    assert not [1 for n, d in SENT if n == "SendMessage" and d["chat_id"] == SUPER], "begona odam spam qila oldi"
    await feed(cb_update(SUPER, f"sca:{D}"), "taklifni qabul qilish")
    assert D in await channels() and any("qo'shildi" in x for x in texts()), SENT
    await feed(bot_status_update(D, "Yangi D", by=SUPER, old="left", new="administrator"), "qo'shilgan kanal uchun taklif takrorlanmaydi")
    assert not [1 for n, d in SENT if n == "SendMessage"], SENT

    # bot kanaldan chiqarildi
    await feed(bot_status_update(A, "Asosiy A", by=SUPER, old="administrator", new="left"), "bot A dan chiqarildi")
    ch = await channels()
    assert not ch[A].is_active and not ch[A].is_default and ch[D].is_default and ch[D].is_active, ch
    assert any(n == "SendMessage" and d["chat_id"] == SUPER and "adminligi olib tashlandi" in d["text"] for n, d in SENT), SENT
    print("✅ bot chiqarilgan kanal to'xtatildi, asosiy kanal D ga o'tdi, superuserga xabar bordi")

    # ================= HECH QANDAY KANAL YO'Q
    async with session_factory() as s:
        await s.execute(delete(StorageChannel))
        await s.commit()
    await upload("kanal yo'q")
    assert any("Storage kanal qo'shilmagan" in x for x in texts()), SENT

    async with session_factory() as s:
        await s.execute(delete(VideoFile))
        await s.execute(delete(Movie))
        await s.execute(delete(StorageChannel))
        await s.execute(delete(User).where(User.id == USER))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
