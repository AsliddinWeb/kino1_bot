"""2-bosqich smoke-testi: kino/serial qo'shish, kod bo'yicha yuborish, VIP qulf, serial tugmalari, deep-link.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_movies
"""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db.models import Episode, Movie, RequiredChannel, Season, StorageChannel, User, VideoFile
from app.db.session import session_factory
from app.services.storage import seed_from_env
from app.main import build_dispatcher
from tests.smoke import SENT, FakeSession, cb_update, msg_update, video_update


def names():
    return [n for n, _ in SENT]


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())
    admin = next(iter(settings.superusers))
    user, newbie = 888000001, 888000002
    storage = settings.storage_channels[0]

    async def feed(update, label):
        SENT.clear()
        await dp.feed_update(bot, update)
        print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:40]) for n, d in SENT]}")

    async with session_factory() as s:
        await s.execute(delete(Movie))
        await s.execute(delete(RequiredChannel))  # oldingi testlardan qolgan majburiy kanallar bo'lmasin
        await s.execute(delete(StorageChannel))
        await s.execute(delete(User).where(User.id.in_([user, newbie])))
        await s.commit()

    await seed_from_env()  # .env dagi STORAGE_CHANNEL_IDS → storage_channels jadvali

    # ---- foydalanuvchi ro'yxatdan o'tadi (uz)
    await feed(msg_update(user, "/start"), "user /start")
    await feed(cb_update(user, "lang:uz"), "user til uz")

    # ---- ADMIN: kino qo'shish
    await feed(msg_update(admin, "🎬 Kinolar"), "admin kinolar bo'limi")
    await feed(msg_update(admin, "➕ Kino qo'shish"), "kino qo'shish")
    await feed(cb_update(admin, "al:uz"), "video tili uz")
    await feed(video_update(admin), "video yuborildi")
    assert copies() and copies()[0]["chat_id"] == storage, "video storage kanalga ko'chirilmadi"
    await feed(msg_update(admin, "Test Kino"), "nom uz")
    await feed(msg_update(admin, "Тест Кино"), "nom ru")
    await feed(msg_update(admin, "abc"), "yil xato")
    assert any("to'g'ri" in x for x in texts())
    await feed(msg_update(admin, "2023"), "yil")
    await feed(msg_update(admin, "Jangari"), "janr")
    await feed(cb_update(admin, "skip"), "davomiylik skip")
    await feed(msg_update(admin, "Qiziqarli tavsif"), "tavsif uz")
    await feed(cb_update(admin, "skip"), "tavsif ru skip")
    await feed(cb_update(admin, "skip"), "poster skip → tasdiqlash")
    assert any("Tekshiring" in x for x in texts()), SENT
    await feed(cb_update(admin, "av:save"), "saqlash")
    async with session_factory() as s:
        movie = await s.scalar(select(Movie).where(Movie.title_uz == "Test Kino"))
        files = list((await s.scalars(select(VideoFile).where(VideoFile.movie_id == movie.id))).all())
    assert movie and movie.code == 1000 and len(files) == 1 and files[0].lang == "uz", (movie, files)
    print(f"   kino saqlandi: kod={movie.code}, video={files[0].storage_chat_id}/{files[0].message_id}")

    # ---- FOYDALANUVCHI: kod yuboradi (VIP emas → protect_content=True)
    await feed(msg_update(user, "1000"), "user kod 1000")
    assert "CopyMessage" in names() and copies()[0]["protect_content"] is True, SENT
    assert any("Test Kino" in x for x in texts())
    await feed(msg_update(user, "9999"), "mavjud bo'lmagan kod")
    assert any("topilmadi" in x for x in texts())

    # ---- VIP-kino: bepul foydalanuvchiga qulf
    await feed(cb_update(admin, f"am:{movie.id}:vip"), "admin: VIP yoqdi")
    await feed(msg_update(user, "1000"), "user VIP-kinoni so'raydi")
    assert "CopyMessage" not in names() and any("faqat VIP" in x for x in texts()), SENT
    assert any("vip:plans" in str(d.get("reply_markup")) for _, d in SENT)

    # ---- VIP foydalanuvchi: protect_content=False
    async with session_factory() as s:
        u = await s.get(User, user)
        u.vip_until = datetime.now(timezone.utc) + timedelta(days=5)
        await s.commit()
    await feed(msg_update(user, "1000"), "VIP user kodni so'raydi")
    assert copies() and copies()[0]["protect_content"] is False, SENT

    # ---- SERIAL
    await feed(msg_update(admin, "📺 Serial qo'shish"), "serial qo'shish")
    await feed(msg_update(admin, "Test Serial"), "serial nomi")
    for _ in range(7):
        await feed(cb_update(admin, "skip"), "skip")
    await feed(cb_update(admin, "av:save"), "serial saqlash")
    async with session_factory() as s:
        series = await s.scalar(select(Movie).where(Movie.title_uz == "Test Serial"))
    assert series and series.type == "series" and series.code == 1001, series
    await feed(cb_update(admin, f"am:{series.id}:season"), "1-fasl qo'shildi")
    async with session_factory() as s:
        season = await s.scalar(select(Season).where(Season.movie_id == series.id))
    await feed(cb_update(admin, f"ase:{season.id}"), "qism qo'shish rejimi")
    await feed(video_update(admin), "1-qism")
    await feed(video_update(admin), "2-qism")
    await feed(cb_update(admin, "ael:ru"), "til ru ga o'tish")
    await feed(video_update(admin), "3-qism (ru)")
    await feed(cb_update(admin, "aedone"), "tugatish")
    async with session_factory() as s:
        eps = list((await s.scalars(select(Episode).where(Episode.season_id == season.id).order_by(Episode.number))).all())
    assert [e.number for e in eps] == [1, 2, 3], eps

    # foydalanuvchi serialni ochadi
    await feed(msg_update(user, "1001"), "user serial kodi")
    assert any("Qismni tanlang" in x for x in texts()), SENT
    await feed(cb_update(user, f"ep:{eps[0].id}"), "1-qism yuborildi")
    assert copies(), SENT
    markup = str(copies()[0].get("reply_markup"))
    assert f"ep:{eps[1].id}" in markup, markup  # "keyingi" tugmasi
    await feed(cb_update(user, f"ep:{eps[1].id}"), "2-qism (keyingi)")
    await feed(cb_update(user, f"sp:{season.id}:0"), "qismlar ro'yxatiga qaytish")

    # 3-qismni VIP qilamiz, bepul foydalanuvchi ocholmaydi
    await feed(cb_update(admin, f"aevip:{eps[2].id}"), "admin: 3-qism VIP")
    async with session_factory() as s:
        u = await s.get(User, user)
        u.vip_until = None
        await s.commit()
    await feed(cb_update(user, f"ep:{eps[2].id}"), "bepul user VIP-qismni bosdi")
    assert not copies() and any("VIP" in x for x in texts()), SENT

    # ---- DEEP LINK: yangi foydalanuvchi /start m1000 → til → kino
    await feed(cb_update(admin, f"am:{movie.id}:vip"), "admin: VIP o'chirdi")
    await feed(msg_update(newbie, "/start m1000"), "yangi user deep-link")
    assert any("Tilni tanlang" in x for x in texts())
    await feed(cb_update(newbie, "lang:ru"), "til ru → kino avtomatik")
    assert copies() and any("Тест Кино" in x for x in texts()), SENT

    # ---- admin: yashirish va o'chirish
    await feed(cb_update(admin, f"am:{movie.id}:active"), "admin: yashirdi")
    await feed(msg_update(user, "1000"), "yashirin kino")
    assert any("topilmadi" in x for x in texts()), SENT
    await feed(cb_update(admin, f"am:{movie.id}:delok"), "admin: o'chirdi")
    async with session_factory() as s:
        assert await s.scalar(select(Movie).where(Movie.id == movie.id)) is None
        left = await s.scalar(select(VideoFile).where(VideoFile.movie_id == movie.id))
        assert left is None, "video yozuvlari cascade bilan o'chmadi"

    async with session_factory() as s:
        await s.execute(delete(Movie))
        await s.execute(delete(User).where(User.id.in_([user, newbie])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
