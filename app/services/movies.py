import random

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Episode, Movie, Season, VideoFile, ViewLog

CODE_RANGES = ((100, 999), (1000, 9999), (10000, 99999), (100000, 999999))   # 3, 4, 5, 6 xonali

DEFAULT_QUALITY = 720   # foydalanuvchi hali sifat tanlamagan bo'lsa


async def new_code(session: AsyncSession) -> int:
    """Tasodifiy, takrorlanmaydigan kino kodi (100, 101, ... ketma-ketligida emas).

    Avval 3 xonali (100–999). Ular to'liq tugagach 4 xonali, keyin 5 va 6 xonali.
    Unikallik bazadagi UNIQUE cheklov bilan ham kafolatlanadi.
    """
    for lo, hi in CODE_RANGES:
        taken = set((await session.scalars(select(Movie.code).where(Movie.code.between(lo, hi)))).all())
        free = [c for c in range(lo, hi + 1) if c not in taken]
        if free:
            return random.choice(free)
    raise RuntimeError("Bo'sh kino kodi qolmadi")


def _movie_query():
    return select(Movie).options(selectinload(Movie.files), selectinload(Movie.seasons))


async def get_movie_by_code(session: AsyncSession, code: int, active_only: bool = True) -> Movie | None:
    q = _movie_query().where(Movie.code == code)
    if active_only:
        q = q.where(Movie.is_active.is_(True))
    return await session.scalar(q)


async def get_movie(session: AsyncSession, movie_id: int) -> Movie | None:
    return await session.scalar(_movie_query().where(Movie.id == movie_id))


async def get_season(session: AsyncSession, season_id: int) -> Season | None:
    return await session.scalar(
        select(Season)
        .where(Season.id == season_id)
        .options(selectinload(Season.episodes), selectinload(Season.movie))
    )


async def get_episode(session: AsyncSession, episode_id: int) -> Episode | None:
    return await session.scalar(
        select(Episode)
        .where(Episode.id == episode_id)
        .options(selectinload(Episode.files), selectinload(Episode.season).selectinload(Season.movie))
    )


async def list_seasons(session: AsyncSession, movie_id: int) -> list[Season]:
    return list(
        (await session.scalars(select(Season).where(Season.movie_id == movie_id).order_by(Season.number))).all()
    )


async def add_season(session: AsyncSession, movie_id: int) -> Season:
    last = await session.scalar(select(func.max(Season.number)).where(Season.movie_id == movie_id))
    season = Season(movie_id=movie_id, number=(last or 0) + 1)
    session.add(season)
    await session.flush()
    return season


async def add_episode(session: AsyncSession, season_id: int) -> Episode:
    last = await session.scalar(select(func.max(Episode.number)).where(Episode.season_id == season_id))
    episode = Episode(season_id=season_id, number=(last or 0) + 1)
    session.add(episode)
    await session.flush()
    return episode


async def find_video(
    session: AsyncSession, *, movie_id: int | None = None, episode_id: int | None = None, lang: str, quality: int
) -> VideoFile | None:
    q = select(VideoFile).where(VideoFile.lang == lang, VideoFile.quality == quality)
    q = q.where(VideoFile.movie_id == movie_id) if movie_id else q.where(VideoFile.episode_id == episode_id)
    return await session.scalar(q.limit(1))


async def add_video(
    session: AsyncSession,
    *,
    movie_id: int | None = None,
    episode_id: int | None = None,
    lang: str,
    quality: int = 0,
    chat_id: int,
    message_id: int,
    unique_id: str | None,
) -> tuple[VideoFile, bool]:
    """Video qo'shadi; shu til va sifatda video bor bo'lsa — almashtiradi. Qaytaradi: (video, almashtirildimi)."""
    existing = await find_video(session, movie_id=movie_id, episode_id=episode_id, lang=lang, quality=quality)
    if existing:
        existing.storage_chat_id, existing.message_id, existing.file_unique_id = chat_id, message_id, unique_id
        await session.flush()
        return existing, True
    vf = VideoFile(
        movie_id=movie_id, episode_id=episode_id, lang=lang, quality=quality,
        storage_chat_id=chat_id, message_id=message_id, file_unique_id=unique_id,
    )
    session.add(vf)
    await session.flush()
    return vf, False


def rank_files(files: list[VideoFile], lang: str, quality: int | None = None) -> list[VideoFile]:
    """Bitta tildagi videolar, eng mosi birinchi. Til: so'ralgani, bo'lmasa birinchi videoning tili.
    Sifat: so'ralgani yoki unga eng yaqini (so'ralmasa 720p). Belgilanmagan sifat 720p ga yaqin deb olinadi."""
    if not files:
        return []
    ordered = sorted(files, key=lambda f: f.id)
    if not any(f.lang == lang for f in ordered):
        lang = ordered[0].lang
    want = DEFAULT_QUALITY if quality is None else quality

    def distance(f: VideoFile) -> int:
        if f.quality == want:
            return -1
        return abs(f.quality - want) if f.quality else abs(DEFAULT_QUALITY - want) + 1

    return sorted((f for f in ordered if f.lang == lang), key=distance)


async def episode_neighbors(session: AsyncSession, episode: Episode) -> tuple[int | None, int | None]:
    """Oldingi/keyingi qism ID'lari (fasllar bo'ylab)."""
    movie_id = episode.season.movie_id
    ids = list(
        (
            await session.scalars(
                select(Episode.id)
                .join(Season, Season.id == Episode.season_id)
                .where(Season.movie_id == movie_id)
                .order_by(Season.number, Episode.number)
            )
        ).all()
    )
    i = ids.index(episode.id)
    return (ids[i - 1] if i > 0 else None, ids[i + 1] if i + 1 < len(ids) else None)


async def register_view(session: AsyncSession, user_id: int, movie_id: int, episode_id: int | None = None) -> None:
    await session.execute(update(Movie).where(Movie.id == movie_id).values(views=Movie.views + 1))
    session.add(ViewLog(user_id=user_id, movie_id=movie_id, episode_id=episode_id))
