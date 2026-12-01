"""3-bosqich smoke-testi: majburiy kanallar (ochiq/yopiq/zayavkali), obuna darvozasi, tekshirish.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_channels
"""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.types import (
    Chat, ChatJoinRequest, ChatMemberLeft, ChatMemberMember, ChatMemberUpdated, Message, MessageOriginChannel,
    Update, User as TgUser,
)
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db.models import JoinRequest, Movie, RequiredChannel, User, VideoFile
from app.db.session import session_factory
from app.main import build_dispatcher
from tests import smoke
from tests.smoke import (
    FAKE_BOT_NOT_ADMIN, FAKE_BROKEN, FAKE_CHATS, FAKE_MEMBERS, SENT, FakeSession, cb_update, msg_update,
)

PUB, PRIV, REQ, NOADMIN = -1001000000001, -1001000000002, -1001000000003, -1001000000009


def names():
    return [n for n, _ in SENT]


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


def forward_update(uid: int, chat_id: int, title: str) -> Update:
    smoke._mid += 1
    now = datetime.now(timezone.utc)
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=now, chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name="Admin"), text="post",
            forward_origin=MessageOriginChannel(
                type="channel", date=now, chat=Chat(id=chat_id, type="channel", title=title), message_id=7
            ),
        ),
    )


def join_request_update(uid: int, chat_id: int) -> Update:
    smoke._mid += 1
    now = datetime.now(timezone.utc)
    return Update(
        update_id=smoke._mid,
        chat_join_request=ChatJoinRequest(
            chat=Chat(id=chat_id, type="channel", title="Zayavkali"),
            from_user=TgUser(id=uid, is_bot=False, first_name="Tester"), user_chat_id=uid, date=now,
        ),
    )


def left_update(uid: int, chat_id: int) -> Update:
    smoke._mid += 1
    now = datetime.now(timezone.utc)
    tg = TgUser(id=uid, is_bot=False, first_name="Tester")
    return Update(
        update_id=smoke._mid,
        chat_member=ChatMemberUpdated(
            chat=Chat(id=chat_id, type="channel", title="Zayavkali"), from_user=tg, date=now,
            old_chat_member=ChatMemberMember(status="member", user=tg), new_chat_member=ChatMemberLeft(status="left", user=tg),
        ),
    )


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())
    admin = next(iter(settings.superusers))
    uid = 999000001

    FAKE_CHATS.update({
        "@pubchan": Chat(id=PUB, type="channel", title="Ochiq kanal", username="pubchan"),
        PRIV: Chat(id=PRIV, type="channel", title="Yopiq kanal"),
        REQ: Chat(id=REQ, type="channel", title="Zayavkali kanal"),
        NOADMIN: Chat(id=NOADMIN, type="channel", title="Adminsiz kanal"),
    })
    FAKE_BOT_NOT_ADMIN.add(NOADMIN)

    async def feed(update, label):
        SENT.clear()
        await dp.feed_update(bot, update)
        print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:38]) for n, d in SENT]}")

    async with session_factory() as s:
        await s.execute(delete(Movie))
        await s.execute(delete(RequiredChannel))
        await s.execute(delete(JoinRequest))
        await s.execute(delete(User).where(User.id == uid))
        movie = Movie(code=1000, type="movie", title_uz="Kino", views=0)
        s.add(movie)
        await s.flush()
        s.add(VideoFile(movie_id=movie.id, lang="uz", storage_chat_id=-1001234567890, message_id=5))
        await s.commit()

    await feed(msg_update(uid, "/start"), "user /start")
    await feed(cb_update(uid, "lang:uz"), "user til")

    # --- kanal yo'q: darvoza ochiq
    await feed(msg_update(uid, "1000"), "kanallar yo'q → kino keladi")
    assert copies(), SENT

    # --- admin kanal qo'shadi
    await feed(msg_update(admin, "📢 Kanallar"), "admin: kanallar bo'limi")
    await feed(msg_update(admin, "➕ Kanal qo'shish"), "kanal qo'shish")
    await feed(msg_update(admin, "@pubchan"), "ochiq kanal @username")
    await feed(cb_update(admin, "ak:public"), "tur: ochiq")
    await feed(msg_update(admin, "➕ Kanal qo'shish"), "kanal qo'shish")
    await feed(forward_update(admin, PRIV, "Yopiq kanal"), "yopiq kanal forward")
    await feed(cb_update(admin, "ak:private"), "tur: yopiq")
    await feed(msg_update(admin, "➕ Kanal qo'shish"), "kanal qo'shish")
    await feed(msg_update(admin, str(REQ)), "zayavkali kanal ID")
    await feed(cb_update(admin, "ak:join_request"), "tur: zayavkali")
    await feed(msg_update(admin, "➕ Kanal qo'shish"), "kanal qo'shish")
    await feed(msg_update(admin, "@pubchan"), "takroriy kanal")
    assert any("allaqachon" in x for x in texts()), SENT
    await feed(msg_update(admin, "➕ Kanal qo'shish"), "kanal qo'shish")
    await feed(msg_update(admin, str(NOADMIN)), "bot admin emas")
    assert any("admin emas" in x for x in texts()), SENT
    await feed(msg_update(admin, "/cancel"), "bekor")

    async with session_factory() as s:
        chans = list((await s.scalars(select(RequiredChannel).order_by(RequiredChannel.id))).all())
    assert [c.kind for c in chans] == ["public", "private", "join_request"], chans
    assert chans[0].invite_link == "https://t.me/pubchan" and chans[2].invite_link.endswith("jr"), chans

    # --- foydalanuvchi kod yuboradi: obuna darvozasi
    await feed(msg_update(uid, "1000"), "user kodi → obuna talab qilinadi")
    assert not copies(), "obunasiz kino berildi!"
    sent = [d for n, d in SENT if n == "SendMessage"][-1]
    kb = sent["reply_markup"]["inline_keyboard"]
    assert kb[0][0]["callback_data"] == "vip:plans", "VIP tugmasi tepada emas"
    assert [r[0].get("url") for r in kb[1:4]] == [c.invite_link for c in chans], kb
    assert kb[-1][0]["callback_data"] == "chk:1000", kb

    # --- faqat 2 tasiga obuna bo'ladi
    FAKE_MEMBERS[(PUB, uid)] = "member"
    FAKE_MEMBERS[(PRIV, uid)] = "member"
    await feed(cb_update(uid, "chk:1000"), "tekshirish: zayavkali yetishmaydi")
    assert not copies() and any(n == "AnswerCallbackQuery" and d.get("show_alert") for n, d in SENT), SENT
    markup = [d for n, d in SENT if n == "EditMessageReplyMarkup"][-1]["reply_markup"]["inline_keyboard"]
    assert len(markup) == 3, markup  # VIP + 1 ta kanal + tekshirish

    # --- zayavka yuboradi → obuna hisoblanadi
    await feed(join_request_update(uid, REQ), "zayavka yubordi")
    await feed(cb_update(uid, "chk:1000"), "tekshirish → kino")
    assert copies() and "DeleteMessage" in names(), SENT

    # --- zayavkali kanaldan chiqib ketsa, zayavka bekor
    await redis.flushdb()
    await feed(left_update(uid, REQ), "kanaldan chiqdi")
    async with session_factory() as s:
        assert await s.scalar(select(JoinRequest.id).where(JoinRequest.user_id == uid)) is None
    await feed(msg_update(uid, "1000"), "yana obuna talab qilinadi")
    assert not copies(), SENT

    # --- tekshirib bo'lmaydigan kanal: o'tkazib yuboriladi, superuserga xabar
    await feed(join_request_update(uid, REQ), "zayavka qayta")
    FAKE_BROKEN.add(PUB)
    await redis.delete(f"sub:{uid}:{PUB}", f"sub:{uid}:{PRIV}")
    await feed(msg_update(uid, "1000"), "ochiq kanal buzilgan")
    assert copies(), "buzilgan kanal foydalanuvchini to'sib qo'ydi"
    assert any(n == "SendMessage" and d.get("chat_id") == admin and "tekshirib bo'lmadi" in d.get("text", "") for n, d in SENT), SENT
    FAKE_BROKEN.clear()

    # --- admin kanalni to'xtatadi
    await redis.flushdb()
    await feed(msg_update(uid, "/start"), "user")
    async with session_factory() as s:
        await s.execute(delete(JoinRequest))
        await s.commit()
    await feed(msg_update(uid, "1000"), "yana talab")
    assert not copies()
    for c in chans:
        await feed(cb_update(admin, f"chx:{c.id}"), f"admin: kanal {c.id} to'xtatildi")
    await feed(msg_update(uid, "1000"), "hamma kanal o'chiq → kino keladi")
    assert copies(), SENT
    for c in chans:
        await feed(cb_update(admin, f"chx:{c.id}"), f"admin: kanal {c.id} yoqildi")

    # --- VIP darvozadan o'tadi
    await redis.flushdb()
    async with session_factory() as s:
        u = await s.get(User, uid)
        u.vip_until = datetime.now(timezone.utc) + timedelta(days=3)
        await s.commit()
    await feed(msg_update(uid, "1000"), "VIP user obunasiz")
    assert copies() and copies()[0]["protect_content"] is False, SENT

    # --- kanalni o'chirish
    await feed(cb_update(admin, f"chd:{chans[0].id}"), "o'chirish so'rovi")
    await feed(cb_update(admin, f"chd:{chans[0].id}:ok"), "o'chirildi")
    async with session_factory() as s:
        assert await s.get(RequiredChannel, chans[0].id) is None

    async with session_factory() as s:
        await s.execute(delete(Movie))
        await s.execute(delete(RequiredChannel))
        await s.execute(delete(JoinRequest))
        await s.execute(delete(User).where(User.id == uid))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
