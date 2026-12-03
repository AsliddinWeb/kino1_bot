"""Foydalanuvchiga kino/serial yuborish (karta, video, qismlar)."""
import logging
from collections.abc import Callable

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Episode, Movie, User, VideoFile
from app.keyboards.movies import (
    LANG_LABEL, episode_nav_kb, episodes_kb, movie_variants_kb, seasons_kb, vip_buy_kb,
)
from app.config import settings
from app.locales import t
from app.redis_client import get_redis
from app.services import ads, referrals, stats
from app.services import movies as svc
from app.services.access import passes_subscription_gate
from app.utils.text import esc, tg_len

log = logging.getLogger("kinobot.delivery")

CAPTION_LIMIT = 1024


def title_for(movie: Movie, lang: str) -> str:
    """Kino nomi, HTML uchun escape qilingan (barcha chaqiruvlar HTML xabarlarda)."""
    return esc((movie.title_ru if lang == "ru" and movie.title_ru else movie.title_uz) or f"#{movie.code}")


def desc_for(movie: Movie, lang: str) -> str | None:
    return movie.desc_ru if lang == "ru" and movie.desc_ru else movie.desc_uz


def build_card(movie: Movie, lang: str, reserve: int = 0, admin: bool = False) -> str:
    """Kino ma'lumoti (nom, yil, janr, til, tavsif). `reserve` — sarlavhaga keyin qo'shiladigan matn uzunligi
    (masalan bot nomi): tavsif shunga qarab qisqartiriladi, jami 1024 belgidan oshmaydi.
    Ko'rishlar soni va kod faqat admin uchun (`admin=True`); foydalanuvchiga ko'rsatilmaydi."""
    lines = [f"🎬 <b>{title_for(movie, lang)}</b>", ""]
    if movie.year:
        lines.append(t(lang, "card_year", v=movie.year))
    if movie.genres:
        lines.append(t(lang, "card_genres", v=esc(movie.genres)))
    if movie.duration:
        lines.append(t(lang, "card_duration", v=esc(movie.duration)))
    langs = sorted({f.lang for f in (movie.files or [])})
    if langs:
        lines.append(t(lang, "card_lang", v=" / ".join(LANG_LABEL[x] for x in langs)))  # bayroq + to'liq nom
    qualities = sorted({f.quality for f in (movie.files or []) if f.quality})
    if qualities:
        lines.append(t(lang, "card_quality", v=" / ".join(f"{q}p" for q in qualities)))
    if movie.vip_only:
        lines.append(t(lang, "card_vip"))
    if admin:
        lines.append(t(lang, "card_views", v=movie.views or 0))
        lines.append(t(lang, "card_code", v=movie.code))
    head = "\n".join(lines)
    desc = desc_for(movie, lang)
    if desc:
        budget = CAPTION_LIMIT - reserve

        def fits(text: str) -> bool:
            return tg_len(f"{head}\n\n📝 {text}") <= budget

        if fits(esc(desc)):
            head += f"\n\n📝 {esc(desc)}"
        else:
            # Eng uzun sig'adigan qismini ikkilik qidiruv bilan topamiz. Xom matn kesiladi, keyin escape qilinadi:
            # HTML entity (&amp;) o'rtasidan kesilib qolmasin.
            lo, hi = 0, len(desc)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if fits(esc(desc[:mid].rstrip()) + "…"):
                    lo = mid
                else:
                    hi = mid - 1
            if lo >= 20:
                head += f"\n\n📝 {esc(desc[:lo].rstrip())}…"
    return head


async def _bot_tag(bot: Bot) -> str:
    me = await bot.me()
    return f"\n\n🤖 @{me.username}"


async def send_card(bot: Bot, chat_id: int, movie: Movie, lang: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    text = build_card(movie, lang)
    if movie.poster_file_id:
        await bot.send_photo(chat_id, movie.poster_file_id, caption=text, reply_markup=reply_markup)
    else:
        await bot.send_message(chat_id, text, reply_markup=reply_markup)


MISSING_NOTICE_SECONDS = 6 * 3600


async def _report_missing(bot: Bot, f: VideoFile, label: str, error: Exception) -> None:
    """Video kanaldan yuborilmasa (post o'chirilgan / bot admin emas) superuserga xabar (6 soatda 1 marta)."""
    if not await get_redis().set(f"vidmiss:{f.id}", "1", ex=MISSING_NOTICE_SECONDS, nx=True):
        return
    text = (
        f"⚠️ <b>Video foydalanuvchiga yuborilmadi</b>\n🎬 {label}\n"
        f"🗄 Storage: <code>{f.storage_chat_id}</code> • post <code>{f.message_id}</code>\n"
        f"Sabab: {esc(error)}\n\nKanaldagi post o'chirilgan yoki bot kanalda admin emas. "
        "Videoni qayta yuklang («🎞 Videolar») yoki «🗄 Storage kanallar → 🧪 Tekshirish»."
    )
    for admin_id in settings.superusers:
        try:
            await bot.send_message(admin_id, text)
        except TelegramAPIError:
            pass


async def _copy_video(
    bot: Bot, chat_id: int, f: VideoFile, caption: str, protect: bool, markup: InlineKeyboardMarkup | None,
    label: str = "",
) -> bool:
    try:
        await bot.copy_message(
            chat_id, f.storage_chat_id, f.message_id, caption=caption, protect_content=protect, reply_markup=markup
        )
        return True
    except TelegramAPIError as e:
        log.error("Video yuborilmadi (storage %s / msg %s): %s", f.storage_chat_id, f.message_id, e)
        await _report_missing(bot, f, label, e)
        return False


async def _send_first(
    bot: Bot, chat_id: int, files: list[VideoFile], caption: str, protect: bool,
    markup: Callable[[VideoFile], InlineKeyboardMarkup | None], label: str,
) -> bool:
    """Eng mos videoni yuboradi; u kanaldan o'chib ketgan bo'lsa, shu tildagi keyingi sifatni sinaydi."""
    for f in files:
        mark = f"{f.lang}, {f.quality}p" if f.quality else f.lang
        if await _copy_video(bot, chat_id, f, caption, protect, markup(f), label=f"{label}, {mark}"):
            return True
    return False


def _merge_markup(*markups: InlineKeyboardMarkup | None) -> InlineKeyboardMarkup | None:
    rows = [row for m in markups if m for row in m.inline_keyboard]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def send_movie_video(
    bot: Bot, session: AsyncSession, user: User, lang: str, chat_id: int, movie: Movie,
    want_lang: str | None = None, extra_markup: InlineKeyboardMarkup | None = None, want_quality: int | None = None,
) -> None:
    """Kinoni BITTA xabar bilan yuboradi: video + ma'lumot (nom, yil, janr, tavsif) sarlavhada.
    `want_quality` — foydalanuvchi sifat tugmasini bosdi: qayta ko'rish hisoblanmaydi va reklama chiqmaydi."""
    files = svc.rank_files(
        movie.files, want_lang or lang, user.video_quality if want_quality is None else want_quality
    )
    if not files:
        await bot.send_message(chat_id, t(lang, "video_missing"))
        return
    tag = await _bot_tag(bot)
    caption = build_card(movie, lang, reserve=tg_len(tag)) + tag
    ok = await _send_first(
        bot, chat_id, files, caption, protect=not user.is_vip,
        markup=lambda f: _merge_markup(movie_variants_kb(movie.id, movie.files, f, lang), extra_markup),
        label=f"{title_for(movie, lang)} (kod {movie.code})",
    )
    if ok and want_quality is not None:
        return
    if ok:
        await svc.register_view(session, user.id, movie.id)
        await ads.show_ad(bot, session, user, lang, chat_id, "after_movie")
    else:
        await bot.send_message(chat_id, t(lang, "video_missing"))


async def show_series_menu(bot: Bot, session: AsyncSession, lang: str, chat_id: int, movie: Movie) -> None:
    seasons = await svc.list_seasons(session, movie.id)
    if not seasons:
        await bot.send_message(chat_id, t(lang, "series_no_episodes"))
        return
    if len(seasons) == 1:
        season = await svc.get_season(session, seasons[0].id)
        await bot.send_message(
            chat_id,
            t(lang, "choose_episode", title=title_for(movie, lang), n=season.number),
            reply_markup=episodes_kb(season, lang, 0, multi_season=False),
        )
    else:
        await bot.send_message(
            chat_id, t(lang, "choose_season", title=title_for(movie, lang)), reply_markup=seasons_kb(seasons, lang)
        )


async def open_code(
    bot: Bot, session: AsyncSession, user: User, lang: str, chat_id: int, code: int
) -> None:
    """Kod bo'yicha kinoni ochadi: VIP qulf → majburiy obuna → karta → video/qismlar."""
    movie = await svc.get_movie_by_code(session, code)
    if movie is None:
        await bot.send_message(chat_id, t(lang, "code_not_found"))
        return

    if movie.vip_only and not user.is_vip:
        # Faqat qulf xabari: kino nomi va ma'lumoti VIP bo'lmaganlarga ko'rsatilmaydi
        await stats.note_vip_lock(user.id)
        await bot.send_message(chat_id, t(lang, "vip_locked"), reply_markup=vip_buy_kb(lang))
        return

    if not user.is_vip and not await passes_subscription_gate(session, bot, user, lang, chat_id, pending_code=code):
        return

    await referrals.qualify(session, bot, user)  # taklif qilingan foydalanuvchi talabdan o'tdi
    sponsor = await ads.card_markup(session, user, lang)  # kino ostidagi sponsor tugmalari
    if movie.type == "series":
        # Serialda avval karta (poster/ma'lumot), keyin fasl/qism tugmalari
        await send_card(bot, chat_id, movie, lang, reply_markup=sponsor)
        await show_series_menu(bot, session, lang, chat_id, movie)
    else:
        # Kinoda hammasi bitta xabarda: video + ma'lumot
        await send_movie_video(bot, session, user, lang, chat_id, movie, extra_markup=sponsor)


async def send_episode(
    bot: Bot, session: AsyncSession, user: User, lang: str, chat_id: int, episode: Episode, want_lang: str | None = None,
    want_quality: int | None = None,
) -> bool:
    """Qismni yuboradi. VIP qulf bo'lsa False qaytaradi (xabar chiqariladi)."""
    movie = episode.season.movie
    if (movie.vip_only or episode.vip_only) and not user.is_vip:
        await stats.note_vip_lock(user.id)
        await bot.send_message(chat_id, t(lang, "vip_locked"), reply_markup=vip_buy_kb(lang))
        return False
    files = svc.rank_files(
        episode.files, want_lang or lang, user.video_quality if want_quality is None else want_quality
    )
    if not files:
        await bot.send_message(chat_id, t(lang, "video_missing"))
        return True
    prev_id, next_id = await svc.episode_neighbors(session, episode)
    caption = (
        t(lang, "episode_caption", title=title_for(movie, lang), season=episode.season.number, ep=episode.number)
        + await _bot_tag(bot)
    )
    ok = await _send_first(
        bot, chat_id, files, caption, protect=not user.is_vip,
        markup=lambda f: episode_nav_kb(episode, lang, prev_id, next_id, f),
        label=f"{title_for(movie, lang)} (kod {movie.code}), {episode.season.number}-fasl {episode.number}-qism",
    )
    if ok and want_quality is not None:
        return True
    if ok:
        await svc.register_view(session, user.id, movie.id, episode.id)
        await ads.show_ad(bot, session, user, lang, chat_id, "after_movie")
    else:
        await bot.send_message(chat_id, t(lang, "video_missing"))
    return True
