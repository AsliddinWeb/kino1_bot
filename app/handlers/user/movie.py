from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.keyboards.movies import episodes_kb, seasons_kb
from app.locales import t
from app.services import movies as svc
from app.services.access import passes_subscription_gate
from app.services.delivery import open_code, send_episode, send_movie_video, title_for

router = Router(name="user_movie")


@router.message(F.text.regexp(r"^\s*\d{1,9}\s*$"))
async def by_code(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    await open_code(message.bot, session, user, lang, message.chat.id, int(message.text))


async def _gate_ok(call: CallbackQuery, session: AsyncSession, user: User, lang: str, code: int) -> bool:
    if user.is_vip:
        return True
    return await passes_subscription_gate(session, call.bot, user, lang, call.message.chat.id, pending_code=code)


def _picked_quality(user: User, parts: list[str]) -> int | None:
    """Sifat tugmasi («mv:5:uz:480») bosilganmi. Tanlov eslab qolinadi: keyingi kino va qismlar ham shu sifatda keladi."""
    if len(parts) < 4:
        return None
    quality = int(parts[3])
    if quality:   # 0 — «asl sifat», boshqa kinolarga ma'nosi yo'q
        user.video_quality = quality
    return quality


@router.callback_query(F.data.startswith("mv:"))
async def movie_variant(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    parts = call.data.split(":")
    movie = await svc.get_movie(session, int(parts[1]))
    await call.answer()
    if not movie or not movie.is_active:
        return
    if movie.vip_only and not user.is_vip:
        return await call.message.answer(t(lang, "vip_locked"))
    if await _gate_ok(call, session, user, lang, movie.code):
        await send_movie_video(
            call.bot, session, user, lang, call.message.chat.id, movie, want_lang=parts[2],
            want_quality=_picked_quality(user, parts),
        )


async def _edit(call: CallbackQuery, text: str, markup) -> None:
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:
        pass  # xabar o'zgarmagan bo'lsa Telegram xato beradi — e'tibor bermaymiz


@router.callback_query(F.data.startswith("sl:"))
async def season_list(call: CallbackQuery, session: AsyncSession, lang: str) -> None:
    movie = await svc.get_movie(session, int(call.data.split(":")[1]))
    await call.answer()
    if not movie:
        return
    seasons = await svc.list_seasons(session, movie.id)
    await _edit(call, t(lang, "choose_season", title=title_for(movie, lang)), seasons_kb(seasons, lang))


@router.callback_query(F.data.startswith("sn:"))
@router.callback_query(F.data.startswith("sp:"))
async def episode_list(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    parts = call.data.split(":")
    season = await svc.get_season(session, int(parts[1]))
    await call.answer()
    if not season:
        return
    movie = season.movie
    if movie.vip_only and not user.is_vip:
        return await call.message.answer(t(lang, "vip_locked"))
    page = int(parts[2]) if len(parts) > 2 else 0
    multi = len(await svc.list_seasons(session, movie.id)) > 1
    await _edit(
        call,
        t(lang, "choose_episode", title=title_for(movie, lang), n=season.number),
        episodes_kb(season, lang, page, multi),
    )


@router.callback_query(F.data.startswith("ep:"))
@router.callback_query(F.data.startswith("epl:"))
async def episode(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    parts = call.data.split(":")
    ep = await svc.get_episode(session, int(parts[1]))
    if not ep or not ep.season.movie.is_active:
        return await call.answer()
    movie = ep.season.movie
    if (movie.vip_only or ep.vip_only) and not user.is_vip:
        await call.answer(t(lang, "episode_vip_locked"), show_alert=True)
        return await send_episode(call.bot, session, user, lang, call.message.chat.id, ep)
    await call.answer()
    if not await _gate_ok(call, session, user, lang, movie.code):
        return
    want = parts[2] if parts[0] == "epl" else None
    await send_episode(
        call.bot, session, user, lang, call.message.chat.id, ep, want_lang=want, want_quality=_picked_quality(user, parts)
    )


@router.callback_query(F.data == "noop")
async def noop(call: CallbackQuery) -> None:
    await call.answer()
