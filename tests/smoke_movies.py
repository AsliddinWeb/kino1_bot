"""2-bosqich smoke-testi: kino/serial qo'shish, kod bo'yicha yuborish, VIP qulf, serial tugmalari, deep-link.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_movies
"""
import asyncio
import re
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete, select, update

from app.config import settings
from app.db.models import Episode, Movie, RequiredChannel, Season, StorageChannel, User, VideoFile
from app.db.session import session_factory
from app.services.storage import seed_from_env
from app.utils.text import tg_len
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
    preview = " ".join(x for x in texts() if "Tekshiring" in x)
    assert preview, SENT
    m_code = re.search(r"Kod: <code>(\d+)</code>", preview)
    assert m_code and "Ko'rishlar" in preview, f"adminga tasdiqlashda kod va ko'rishlar ko'rinishi kerak: {preview}"
    assert "🇺🇿 O'zbekcha" in preview, preview
    await feed(cb_update(admin, "av:save"), "saqlash")
    async with session_factory() as s:
        movie = await s.scalar(select(Movie).where(Movie.title_uz == "Test Kino"))
        files = list((await s.scalars(select(VideoFile).where(VideoFile.movie_id == movie.id))).all())
    assert movie and 100 <= movie.code <= 999 and len(files) == 1 and files[0].lang == "uz", (movie, files)
    assert movie.code == int(m_code.group(1)), f"tasdiqlashdagi kod ({m_code.group(1)}) saqlangan koddan ({movie.code}) farq qiladi"
    print(f"   kino saqlandi: tasodifiy 3 xonali kod={movie.code} (tasdiqlashdagi bilan bir xil)")
    async with session_factory() as s:   # keyingi qadamlar aniq kod bilan yozilgan: 1000 ga o'rnatamiz
        await s.execute(update(Movie).where(Movie.id == movie.id).values(code=1000))
        await s.commit()

    # ---- FOYDALANUVCHI: kod yuboradi (VIP emas → protect_content=True)
    await feed(msg_update(user, "1000"), "user kod 1000")
    assert "CopyMessage" in names() and copies()[0]["protect_content"] is True, SENT
    assert any("Test Kino" in x for x in texts())
    # Kino BITTA xabarda keladi: alohida matn/poster xabari yo'q, ma'lumot video sarlavhasida
    assert [n for n in names() if n in ("SendMessage", "SendPhoto")] == [], f"kino bir nechta xabar bo'lib keldi: {names()}"
    assert len(copies()) == 1, SENT
    caption = copies()[0]["caption"]
    for part in ("Test Kino", "Yil: 2023", "Janr: Jangari", "🇺🇿 O'zbekcha", "Qiziqarli tavsif", "@kinotestbot"):
        assert part in caption, f"sarlavhada '{part}' yo'q: {caption}"
    for hidden in ("Ko'rishlar", "Kod:", "1000"):
        assert hidden not in caption, f"foydalanuvchiga '{hidden}' ko'rinmasligi kerak: {caption}"
    print("✅ kino bitta xabarda keldi: video + ma'lumot sarlavhada; ko'rishlar va kod yashirin; til bayroq + to'liq nom")
    await feed(msg_update(user, "9999"), "mavjud bo'lmagan kod")
    assert any("topilmadi" in x for x in texts())

    # ---- uzun tavsif: sarlavha 1024 belgidan oshmasligi va bot nomi saqlanib qolishi kerak
    async with session_factory() as s:
        await s.execute(update(Movie).where(Movie.id == movie.id).values(desc_uz="Uzun tavsif. " * 300))
        await s.commit()
    await feed(msg_update(user, "1000"), "uzun tavsifli kino")
    long_caption = copies()[0]["caption"]
    assert tg_len(long_caption) <= 1024, f"sarlavha {tg_len(long_caption)} belgi (limit 1024)"
    assert long_caption.endswith("@kinotestbot") and "…" in long_caption and "O'zbekcha" in long_caption, long_caption
    print(f"✅ uzun tavsif qisqartirildi: sarlavha {tg_len(long_caption)} belgi (Telegram hisobida), til va bot nomi saqlandi")
    async with session_factory() as s:
        await s.execute(update(Movie).where(Movie.id == movie.id).values(desc_uz="Qiziqarli tavsif"))
        await s.commit()

    # ---- VIP-kino: bepul foydalanuvchiga qulf
    await feed(cb_update(admin, f"am:{movie.id}:vip"), "admin: VIP yoqdi")
    await feed(msg_update(user, "1000"), "user VIP-kinoni so'raydi")
    assert "CopyMessage" not in names() and any("faqat VIP" in x for x in texts()), SENT
    # Faqat bitta xabar (qulf + VIP tugmasi); kino nomi, janr, til kabi ma'lumot ko'rsatilmaydi
    assert [n for n in names() if n in ("SendMessage", "SendPhoto")] == ["SendMessage"], f"qulfda bitta xabar bo'lishi kerak: {names()}"
    assert not any(w in " ".join(texts()) for w in ("Test Kino", "Janr", "Yil:", "Til:")), "VIP kino ma'lumoti sizib chiqdi"
    print("✅ VIP kino: bepul foydalanuvchiga faqat qulf xabari, kino nomi/ma'lumoti ko'rinmaydi")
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
    assert series and series.type == "series" and 100 <= series.code <= 999, series
    async with session_factory() as s:
        await s.execute(update(Movie).where(Movie.id == series.id).values(code=1001))
        await s.commit()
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

    # ---- KOD GENERATORI: tasodifiy, 3 xonali, takrorlanmaydi; tugasa 4 xonali, keyin 5 xonali
    from sqlalchemy import insert

    from app.services import movies as msvc

    async def fill(lo: int, hi: int) -> None:
        async with session_factory() as s:
            await s.execute(insert(Movie), [{"code": c, "type": "movie", "title_uz": "x"} for c in range(lo, hi)])
            await s.commit()

    async def gen(n: int) -> list[int]:
        async with session_factory() as s:
            return [await msvc.new_code(s) for _ in range(n)]

    async with session_factory() as s:   # oldingi qadamlardan qolgan kodlar hisobni buzmasin
        await s.execute(delete(Movie))
        await s.commit()
    codes = await gen(300)
    assert all(100 <= c <= 999 for c in codes), "kod 3 xonali bo'lishi kerak"
    assert len(set(codes)) > 200, "kodlar tasodifiy bo'lishi kerak (takror kam)"
    assert codes != sorted(codes) and any(abs(b - a) != 1 for a, b in zip(codes, codes[1:])), "kodlar ketma-ket (100, 101...) bo'lmasligi kerak"
    print(f"✅ 300 ta kod: hammasi 3 xonali, ketma-ket emas (masalan {codes[:5]})")

    await fill(100, 999)   # 899 / 900: bitta bo'sh kod (999) qoldi
    assert set(await gen(20)) == {999}, "oxirgi bo'sh 3 xonali kod berilishi kerak"
    print("✅ oxirgi bo'sh 3 xonali kodgacha ishlatiladi")
    await fill(999, 1000)
    assert all(1000 <= c <= 9999 for c in await gen(100)), "4 xonaliga o'tishi kerak"
    print("✅ 3 xonali kodlar tugagach 4 xonali kodga o'tildi")
    await fill(1000, 9999)
    assert set(await gen(5)) == {9999}, "oxirgi bo'sh 4 xonali kod berilishi kerak"
    await fill(9999, 10000)
    assert all(10000 <= c <= 99999 for c in await gen(20)), "5 xonaliga o'tishi kerak"
    print("✅ 4 xonali kodlar tugagach 5 xonali kodga o'tildi")

    # bazadagi UNIQUE cheklov
    from sqlalchemy.exc import IntegrityError
    try:
        async with session_factory() as s:
            s.add(Movie(code=1100, type="movie", title_uz="dublikat"))
            await s.commit()
        raise AssertionError("bir xil kodli ikkinchi kino saqlandi!")
    except IntegrityError:
        print("✅ bazadagi UNIQUE cheklov: bir xil kod ikki marta saqlanmaydi")

    async with session_factory() as s:
        await s.execute(delete(Movie))
        await s.execute(delete(User).where(User.id.in_([user, newbie])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
