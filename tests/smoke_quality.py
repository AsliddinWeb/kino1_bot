"""Video sifatlari: aniqlash, admin qo'shish/tuzatish/o'chirish, foydalanuvchi tanlovi va eslab qolish.

    docker compose run --rm --no-deps -e STORAGE_CHANNEL_IDS=-1001234567890 -e THROTTLE_LIMIT=1000 \
        -v "$PWD/tests:/app/tests" bot python -m tests.smoke_quality
"""
import asyncio
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import Chat, Document, Message, Update, User as TgUser, Video
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db.models import Movie, RequiredChannel, Season, StorageChannel, User, VideoFile, ViewLog
from app.db.session import session_factory
from app.main import build_dispatcher
from app.services.storage import seed_from_env
from app.utils.quality import detect_quality
from tests import smoke
from tests.smoke import FAKE_SOURCE_GONE, SENT, FakeSession, cb_update, msg_update, video_update

ADMIN = next(iter(settings.superusers))
UID = 889000001


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def copies():
    return [d for n, d in SENT if n == "CopyMessage"]


def buttons(d) -> dict[str, str]:
    return {b["text"]: b.get("callback_data") for row in (d.get("reply_markup") or {}).get("inline_keyboard", []) for b in row}


def message(**kw) -> Message:
    smoke._mid += 1
    return Message(
        message_id=smoke._mid, date=datetime.now(timezone.utc), chat=Chat(id=ADMIN, type="private"),
        from_user=TgUser(id=ADMIN, is_bot=False, first_name="A"), **kw,
    )


def video(w, h, name=None):
    return message(video=Video(file_id="v", file_unique_id="v", width=w, height=h, duration=1, file_name=name))


def doc(name="kino.mkv"):
    return message(document=Document(file_id="d", file_unique_id=f"d{smoke._mid}", file_name=name, mime_type="video/x-matroska"))


def doc_update(name="kino.mkv") -> Update:
    m = doc(name)
    return Update(update_id=m.message_id, message=m)


def test_detect():
    cases = [
        (video(1920, 1080), 1080), (video(1920, 800), 1080), (video(1280, 536), 720), (video(1280, 720), 720),
        (video(854, 480), 480), (video(640, 360), 360), (video(720, 1280), 720), (video(1440, 1080), 1080),
        (video(3840, 2160), 2160), (video(0, 0), 0), (video(0, 0, "Film.720p.mp4"), 720),
        (doc("Film 1080p.mkv"), 1080), (doc("Film.480P.mkv"), 480), (doc("Film 2024.mkv"), 0), (doc("x1720p.mkv"), 0),
    ]
    for m, want in cases:
        got = detect_quality(m)
        assert got == want, (m.video or m.document, got, want)
    print(f"✅ sifatni aniqlash: {len(cases)} holat")


async def main():
    test_detect()
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    async def feed(u, label):
        SENT.clear()
        await dp.feed_update(bot, u)
        print(f"✅ {label}: {[(n, (d.get('text') or d.get('caption') or '')[:34]) for n, d in SENT]}")

    async def files(**where) -> dict[tuple[str, int], VideoFile]:
        async with session_factory() as s:
            rows = (await s.scalars(select(VideoFile).filter_by(**where))).all()
        assert len({(f.lang, f.quality) for f in rows}) == len(rows), f"takroriy til+sifat: {[(f.lang, f.quality) for f in rows]}"
        return {(f.lang, f.quality): f for f in rows}

    async def views() -> int:
        async with session_factory() as s:
            return len((await s.scalars(select(ViewLog).where(ViewLog.user_id == UID))).all())

    async def user() -> User:
        async with session_factory() as s:
            return await s.get(User, UID)

    async def move(file_id: int, chat_id: int):
        async with session_factory() as s:
            (await s.get(VideoFile, file_id)).storage_chat_id = chat_id
            await s.commit()

    async def clean():
        async with session_factory() as s:
            for m in (Movie, RequiredChannel, StorageChannel):
                await s.execute(delete(m))
            await s.execute(delete(ViewLog).where(ViewLog.user_id == UID))
            await s.execute(delete(User).where(User.id == UID))
            await s.commit()

    await clean()
    await seed_from_env()
    await feed(msg_update(UID, "/start"), "user")
    await feed(cb_update(UID, "lang:uz"), "til")

    print("--- admin: kino qo'shishda bir nechta sifat")
    await feed(msg_update(ADMIN, "➕ Kino qo'shish"), "boshlash")
    await feed(cb_update(ADMIN, "al:uz"), "til")
    await feed(video_update(ADMIN, 1920, 800), "1-video")
    assert any("1080p" in x for x in texts()) and any("Nomini yuboring" in x for x in texts()), SENT
    await feed(video_update(ADMIN, 1280, 720), "2-video (nom so'ralayotganda)")
    assert any("720p" in x for x in texts()), SENT
    await feed(video_update(ADMIN, 1280, 720), "720p qayta yuborildi")
    assert any("almashtirildi" in x for x in texts()), SENT
    await feed(doc_update(), "3-video: fayl, sifati noma'lum")
    b1 = buttons(next(d for n, d in SENT if n == "SendMessage" and d.get("reply_markup") and "belgilanmagan" in d["text"]))
    await feed(doc_update(), "4-video: yana noma'lum")
    b2 = buttons(next(d for n, d in SENT if n == "SendMessage" and d.get("reply_markup") and "belgilanmagan" in d["text"]))
    await feed(cb_update(ADMIN, b1["720p"]), "band sifatni tanlash")
    assert any("allaqachon bor" in x for x in texts()), SENT
    await feed(msg_update(ADMIN, "Sifatli Kino"), "nom")
    for _ in range(7):
        await feed(cb_update(ADMIN, "skip"), "skip")
    await feed(cb_update(ADMIN, "av:save"), "saqlash: ikkita belgilanmagan")
    assert any("sifati belgilanmagan" in x for x in texts()), SENT
    async with session_factory() as s:
        assert await s.scalar(select(Movie)) is None, "belgilanmagan ikkita video bilan saqlandi"
    await feed(cb_update(ADMIN, b1["480p"]), "3-video = 480p (tasdiqlash yangilanadi)")
    assert any("Tekshiring" in x and "480p / 720p / 1080p" in x for x in texts()), SENT
    await feed(cb_update(ADMIN, b2["360p"]), "4-video = 360p")
    await feed(cb_update(ADMIN, "av:save"), "saqlash")
    async with session_factory() as s:
        movie = await s.scalar(select(Movie))
    vf = await files(movie_id=movie.id)
    assert set(vf) == {("uz", 360), ("uz", 480), ("uz", 720), ("uz", 1080)}, vf
    assert any("uz (360p, 480p, 720p, 1080p)" in x for x in texts()), SENT

    print("--- foydalanuvchi")
    await feed(msg_update(UID, str(movie.code)), "kod → 720p birinchi keladi")
    assert len(copies()) == 1 and copies()[0]["message_id"] == vf["uz", 720].message_id, SENT
    assert "Sifat: 360p / 480p / 720p / 1080p" in copies()[0]["caption"], copies()
    kb = buttons(copies()[0])
    assert kb == {"360p": f"mv:{movie.id}:uz:360", "480p": f"mv:{movie.id}:uz:480", "✅ 720p": "noop", "1080p": f"mv:{movie.id}:uz:1080"}, kb
    assert await views() == 1
    await feed(cb_update(UID, kb["480p"]), "480p tanlandi")
    assert copies()[0]["message_id"] == vf["uz", 480].message_id and "✅ 480p" in buttons(copies()[0]), SENT
    assert await views() == 1, "sifat almashtirish qayta ko'rish deb hisoblandi"
    assert (await user()).video_quality == 480
    await feed(msg_update(UID, str(movie.code)), "keyingi safar 480p eslab qolingan")
    assert copies()[0]["message_id"] == vf["uz", 480].message_id, SENT

    gone = -1008880000001   # 480p turgan kanal: undan nusxalab bo'lmaydi
    home = vf["uz", 480].storage_chat_id
    await move(vf["uz", 480].id, gone)
    FAKE_SOURCE_GONE.add(gone)
    await feed(msg_update(UID, str(movie.code)), "480p posti o'chgan → yaqin sifat")
    assert copies()[-1]["message_id"] == vf["uz", 360].message_id and not any("mavjud emas" in x for x in texts()), SENT
    assert any("yuborilmadi" in x and "480p" in x for x in texts()), "superuserga xabar bormadi"
    FAKE_SOURCE_GONE.clear()
    await move(vf["uz", 480].id, home)

    print("--- admin: videolarni boshqarish")
    await feed(cb_update(ADMIN, f"vfs:movie:{movie.id}"), "videolar ro'yxati")
    assert any("4 ta video" in x for x in texts()), SENT
    await feed(cb_update(ADMIN, f"vfq:{vf['uz', 360].id}:480"), "band sifatga o'zgartirish")
    assert any("allaqachon bor" in x for x in texts()) and ("uz", 360) in await files(movie_id=movie.id), SENT
    await feed(cb_update(ADMIN, f"vfd:{vf['uz', 360].id}"), "o'chirish so'rovi")
    assert ("uz", 360) in await files(movie_id=movie.id)
    await feed(cb_update(ADMIN, f"vfd:{vf['uz', 360].id}:ok"), "o'chirish")
    assert ("uz", 360) not in await files(movie_id=movie.id)
    await feed(cb_update(ADMIN, f"am:{movie.id}:var"), "video qo'shish")
    await feed(cb_update(ADMIN, "avl:ru"), "rus tili")
    await feed(video_update(ADMIN, 1280, 720), "ru 720p")
    await feed(video_update(ADMIN, 854, 480), "ru 480p (ketma-ket)")
    await feed(video_update(ADMIN, 1280, 720), "ru 720p qayta")
    assert any("almashtirildi" in x for x in texts()), SENT
    await feed(doc_update(), "noma'lum fayl → so'raydi")
    assert any("aniqlab bo'lmadi" in x for x in texts()) and ("ru", 0) not in await files(movie_id=movie.id), SENT
    await feed(video_update(ADMIN, 640, 360), "javobsiz yana video")
    assert any("Avval oldingi" in x for x in texts()) and ("ru", 360) not in await files(movie_id=movie.id), SENT
    await feed(cb_update(ADMIN, "avp:1080"), "1080p deb belgilandi")
    await feed(cb_update(ADMIN, "avdone"), "tugatish")
    assert set(await files(movie_id=movie.id)) == {("uz", 480), ("uz", 720), ("uz", 1080), ("ru", 480), ("ru", 720), ("ru", 1080)}
    await feed(msg_update(UID, str(movie.code)), "til tugmasi bitta bo'lib chiqadi")
    kb = buttons(copies()[0])
    assert kb["🇷🇺 Русский"] == f"mv:{movie.id}:ru" and len(kb) == 4, kb
    await feed(cb_update(UID, kb["🇷🇺 Русский"]), "rus tili: 480p saqlanadi")
    assert copies()[0]["message_id"] == (await files(movie_id=movie.id))["ru", 480].message_id, SENT

    print("--- eski (sifatsiz) kino")
    async with session_factory() as s:
        old = Movie(code=777, type="movie", title_uz="Eski")
        s.add(old)
        await s.flush()
        s.add(VideoFile(movie_id=old.id, lang="uz", storage_chat_id=settings.storage_channels[0], message_id=4242))
        await s.commit()
    await feed(msg_update(UID, "777"), "bitta video: tugmasiz, avvalgidek")
    assert copies()[0]["message_id"] == 4242 and not buttons(copies()[0]) and "Sifat" not in copies()[0]["caption"], SENT
    async with session_factory() as s:
        s.add(VideoFile(movie_id=old.id, lang="uz", quality=480, storage_chat_id=settings.storage_channels[0], message_id=4343))
        await s.commit()
    await feed(msg_update(UID, "777"), "480p qo'shildi")
    kb = buttons(copies()[0])
    assert copies()[0]["message_id"] == 4343 and kb["Asl sifat"] == f"mv:{old.id}:uz:0", kb
    await feed(cb_update(UID, kb["Asl sifat"]), "asl sifat")
    assert copies()[0]["message_id"] == 4242 and (await user()).video_quality == 480, SENT

    print("--- serial qismi")
    async with session_factory() as s:
        series = Movie(code=778, type="series", title_uz="Serial")
        s.add(series)
        await s.flush()
        season = Season(movie_id=series.id, number=1)
        s.add(season)
        await s.commit()
    await feed(cb_update(ADMIN, f"ase:{season.id}"), "qism qo'shish")
    await feed(video_update(ADMIN, 1920, 1080), "1-qism")
    await feed(video_update(ADMIN, 1920, 1080), "2-qism")
    async with session_factory() as s:
        eps = sorted((await s.scalars(select(VideoFile).where(VideoFile.episode_id.is_not(None)))).all(), key=lambda f: f.id)
    assert [e.quality for e in eps] == [1080, 1080], eps
    for e in eps:
        await feed(cb_update(ADMIN, f"aev:{e.episode_id}"), "qismga video qo'shish")
        await feed(cb_update(ADMIN, "avl:uz"), "til")
        await feed(video_update(ADMIN, 1280, 720), "720p")
    await feed(cb_update(ADMIN, "avdone"), "tugatish")
    ep1, ep2 = eps[0].episode_id, eps[1].episode_id
    await feed(cb_update(UID, f"epl:{ep1}:uz:1080"), "1-qism 1080p")
    kb = buttons(copies()[0])
    assert "✅ 1080p" in kb and kb["720p"] == f"epl:{ep1}:uz:720" and f"ep:{ep2}" in kb.values(), kb
    await feed(cb_update(UID, f"ep:{ep2}"), "keyingi qism ham 1080p")
    assert copies()[0]["message_id"] == (await files(episode_id=ep2))["uz", 1080].message_id, SENT

    await clean()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
