"""Admin: kino va seriallarni qo'shish, tahrirlash, boshqarish (matnlar faqat o'zbekcha)."""
from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Episode, Movie, Season, VideoFile
from app.filters import HasPerm, text_is
from app.keyboards.admin import ADMIN_BUTTON_KEYS
from app.keyboards.movies import LANG_LABEL
from app.locales import LANGS, all_langs, t
from app.locales.uz import T as uz_texts
from app.services import movies as svc
from app.services.audit import log_action
from app.services.delivery import build_card, title_for
from app.services.storage import StorageError, is_video_message, store_video
from app.states.movies import AddEpisodes, AddMovie, AddVariant, EditMovie, FindMovie
from app.utils.quality import QUALITIES, detect_quality
from app.utils.text import esc, tg_len

router = Router(name="admin_movies")
router.message.filter(HasPerm("movies"))
router.callback_query.filter(HasPerm("movies"))

# ---------------------------------------------------------------- umumiy

FALLBACK_NOTE = "\n⚠️ Asosiy storage kanal ishlamadi — zaxira kanalga saqlandi. «🗄 Storage kanallar» ni tekshiring."
ORDER = ["title_uz", "title_ru", "year", "genres", "duration", "desc_uz", "desc_ru", "poster"]
STEP_STATES = {s: getattr(AddMovie, s) for s in ORDER}
TEXT_STATES = [STEP_STATES[s] for s in ORDER if s != "poster"]
PROMPTS = {
    "title_uz": "✏️ Nomini yuboring (o'zbekcha):",
    "title_ru": "🇷🇺 Ruscha nomini yuboring:",
    "year": "📅 Chiqarilgan yilini yuboring (masalan: <code>2023</code>):",
    "genres": "🎭 Janrlarni yuboring (masalan: <i>Jangari, Drama</i>):",
    "duration": "⏱ Davomiyligini yuboring (masalan: <i>1s 45d</i>):",
    "desc_uz": "📝 O'zbekcha tavsifni yuboring:",
    "desc_ru": "📝 Ruscha tavsifni yuboring:",
    "poster": "🖼 Poster (rasm) yuboring:",
}
EDIT_FIELDS = {
    "title_uz": "✏️ Nom (uz)", "title_ru": "🇷🇺 Nom (ru)", "year": "📅 Yil", "genres": "🎭 Janr",
    "duration": "⏱ Davomiyligi", "desc_uz": "📝 Tavsif (uz)", "desc_ru": "📝 Tavsif (ru)", "poster": "🖼 Poster",
}
# Admin FSM paytida menyu tugmasi bosilsa, u matn sifatida qabul qilinmasligi uchun
MENU_TEXTS = (
    {t("uz", k) for k in ADMIN_BUTTON_KEYS}
    | {v for k, v in uz_texts.items() if k.startswith(("adm_", "am_", "ac_", "pl_", "cd_", "pm_", "rf_", "pr_", "ad_", "us_", "bn_", "ax_", "bc_"))}
    | {x for k in ("btn_search", "btn_vip", "btn_profile", "btn_referral", "btn_promo", "btn_lang", "btn_contact", "btn_settings", "btn_admin") for x in all_langs(k)}
)


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "am_add_movie")), KeyboardButton(text=t("uz", "am_add_series"))],
            [KeyboardButton(text=t("uz", "am_find")), KeyboardButton(text=t("uz", "am_storage"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb(skip: bool = False) -> Markup:
    row = []
    if skip:
        row.append(Btn(text="⏭ O'tkazib yuborish", callback_data="skip"))
    row.append(Btn(text="🚫 Bekor qilish", callback_data="cancel"))
    return Markup(inline_keyboard=[row])


def lang_pick_kb(prefix: str) -> Markup:
    return Markup(
        inline_keyboard=[
            [Btn(text=LANG_LABEL[lang], callback_data=f"{prefix}:{lang}") for lang in LANGS],
            [Btn(text="🚫 Bekor qilish", callback_data="cancel")],
        ]
    )


def quality_name(quality: int) -> str:
    return f"{quality}p" if quality else "sifati belgilanmagan"


def quality_row(prefix: str, current: int) -> list[Btn]:
    return [Btn(text=f"{'✅ ' if q == current else ''}{q}p", callback_data=f"{prefix}:{q}") for q in QUALITIES]


async def bot_link(bot, code: int) -> str:
    me = await bot.me()
    return f"https://t.me/{me.username}?start=m{code}"


# ---------------------------------------------------------------- bo'lim menyusi

@router.message(text_is("adm_movies"))
async def open_section(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("🎬 <b>Kinolar bo'limi</b>\nAmalni tanlang 👇", reply_markup=section_kb())


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "cancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- qo'shish (kino / serial)

@router.message(text_is("am_add_movie"))
async def add_movie_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddMovie.lang)
    await state.update_data(kind="movie")
    await message.answer("🌐 Video qaysi tilda?", reply_markup=lang_pick_kb("al"))


@router.message(text_is("am_add_series"))
async def add_series_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.update_data(kind="series")
    await go_step(message, state, "title_uz")


@router.callback_query(AddMovie.lang, F.data.startswith("al:"))
async def add_movie_lang(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(video_lang=call.data.split(":")[1])
    await state.set_state(AddMovie.video)
    await call.message.edit_text(
        "🎞 Videoni yuboring.\n\n"
        "💡 Katta fayl bo'lsa, uni storage kanalga o'zingiz yuklab, o'sha postni shu yerga <b>forward</b> qiling.",
        reply_markup=cancel_kb(),
    )
    await call.answer()


def _draft_videos(data: dict) -> list[list]:
    """Qoralamadagi videolar: [kanal ID, post ID, unique_id, sifat]."""
    if data.get("video"):   # yangilanishdan oldin boshlangan qoralama (bitta video, sifatsiz)
        return [[*data["video"], 0]]
    return data.get("videos") or []


# Nom so'ralayotganda yana video yuborilsa — shu kinoning boshqa sifati
@router.message(AddMovie.video)
@router.message(AddMovie.title_uz, F.video | F.document)
async def add_movie_video(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    if data.get("kind") != "movie":
        return await message.answer("✏️ Serial nomini matn bilan yuboring.", reply_markup=cancel_kb())
    if not is_video_message(message):
        return await message.answer("⚠️ Iltimos, video yuboring.", reply_markup=cancel_kb())
    try:
        stored = await store_video(message.bot, session, message)
    except StorageError as e:
        return await message.answer(f"❌ {e}", reply_markup=cancel_kb())
    videos = _draft_videos(data)
    quality = detect_quality(message)
    item = [stored.chat_id, stored.message_id, stored.unique_id, quality]
    same = next((i for i, v in enumerate(videos) if quality and v[3] == quality), None)
    if same is None:
        videos.append(item)
    else:
        videos[same] = item
    await state.update_data(videos=videos, video=None)
    await message.answer(
        f"✅ Video saqlandi: <b>{quality_name(quality)}</b>{' (oldingisi almashtirildi)' if same is not None else ''} "
        f"({esc(stored.channel_title)}).{FALLBACK_NOTE if stored.fallback else ''}\n\n"
        + ("Sifat noto'g'ri bo'lsa, pastdan to'g'rilang." if quality else "👇 Sifatini belgilang (ixtiyoriy)."),
        reply_markup=Markup(inline_keyboard=[quality_row(f"avq:{stored.message_id}", quality)]),
    )
    await state.set_state(AddMovie.title_uz)
    await message.answer(
        f"{PROMPTS['title_uz']}\n\n🎞 <i>Ixtiyoriy: kinoning boshqa sifati ham bo'lsa (480p, 720p...), avval o'sha videoni yuboring.</i>",
        reply_markup=cancel_kb(),
    )


@router.callback_query(StateFilter(AddMovie), F.data.startswith("avq:"))
async def draft_quality(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    _, message_id, quality = _parse(call.data)
    videos = _draft_videos(await state.get_data())
    item = next((v for v in videos if v[1] == int(message_id)), None)
    if item is None:
        return await call.answer("Bu video almashtirilgan", show_alert=True)
    if item[3] == int(quality):
        return await call.answer()
    if any(v is not item and v[3] == int(quality) for v in videos):
        return await call.answer(f"{quality}p video allaqachon bor", show_alert=True)
    item[3] = int(quality)
    await state.update_data(videos=videos, video=None)
    await call.message.edit_text(
        f"✅ Video saqlandi: <b>{quality}p</b>",
        reply_markup=Markup(inline_keyboard=[quality_row(f"avq:{message_id}", int(quality))]),
    )
    await call.answer(f"✅ {quality}p")
    if await state.get_state() == AddMovie.confirm.state:
        await show_confirm(call.message, state, session)


async def go_step(target: Message, state: FSMContext, step: str) -> None:
    await state.set_state(STEP_STATES[step])
    await target.answer(PROMPTS[step], reply_markup=cancel_kb(skip=step != "title_uz"))


def _next(step: str) -> str | None:
    i = ORDER.index(step) + 1
    return ORDER[i] if i < len(ORDER) else None


def _current_step(state_name: str) -> str:
    return state_name.split(":")[1]


async def _advance(target: Message, state: FSMContext, session: AsyncSession, step: str) -> None:
    nxt = _next(step)
    if nxt:
        await go_step(target, state, nxt)
    else:
        await show_confirm(target, state, session)


@router.message(StateFilter(*TEXT_STATES), F.text)
async def add_text_step(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS or text.startswith("/"):
        await state.clear()
        return await message.answer("🚫 Jarayon bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    step = _current_step(await state.get_state())
    value: str | int = text
    if step == "year":
        if not text.isdigit() or not 1900 <= int(text) <= 2100:
            return await message.answer("⚠️ Yilni to'g'ri kiriting (masalan: 2023).", reply_markup=cancel_kb(skip=True))
        value = int(text)
    await state.update_data(**{step: value})
    await _advance(message, state, session, step)


@router.message(AddMovie.poster, F.photo)
async def add_poster(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.update_data(poster=message.photo[-1].file_id)
    await _advance(message, state, session, "poster")


@router.message(AddMovie.poster)
async def add_poster_wrong(message: Message) -> None:
    await message.answer("⚠️ Rasm (foto) yuboring yoki o'tkazib yuboring.", reply_markup=cancel_kb(skip=True))


@router.callback_query(StateFilter(*[STEP_STATES[s] for s in ORDER]), F.data == "skip")
async def skip_step(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    step = _current_step(await state.get_state())
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer()
    await _advance(call.message, state, session, step)


def _draft_movie(data: dict, code: int, preview: bool = True) -> Movie:
    movie = Movie(
        code=code, type=data["kind"], title_uz=data.get("title_uz", ""), title_ru=data.get("title_ru"),
        desc_uz=data.get("desc_uz"), desc_ru=data.get("desc_ru"), year=data.get("year"),
        genres=data.get("genres"), duration=data.get("duration"), poster_file_id=data.get("poster"),
        vip_only=bool(data.get("vip_only")), views=0,
    )
    if preview and data["kind"] == "movie" and data.get("video_lang"):
        movie.files = [   # faqat ko'rinish uchun
            VideoFile(lang=data["video_lang"], quality=v[3], storage_chat_id=0, message_id=0) for v in _draft_videos(data)
        ]
    return movie


def confirm_kb(vip: bool) -> Markup:
    return Markup(
        inline_keyboard=[
            [Btn(text=f"💎 Faqat VIP: {'✅ Ha' if vip else '❌ Yo`q'}", callback_data="av:vip")],
            [Btn(text="✅ Saqlash", callback_data="av:save"), Btn(text="🚫 Bekor qilish", callback_data="cancel")],
        ]
    )


async def show_confirm(target: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.set_state(AddMovie.confirm)
    data = await state.get_data()
    code = data.get("code") or await svc.new_code(session)
    await state.update_data(code=code)   # tasdiqlashda ko'rsatilgan kod saqlanganida ham shu bo'lsin
    draft = _draft_movie(data, code)
    prefix = "👀 <b>Tekshiring:</b>\n\n"
    # reserve: poster bo'lsa sarlavha 1024 belgidan oshmasin (kesib qo'yish HTML ni buzardi)
    preview = prefix + build_card(draft, "uz", reserve=tg_len(prefix), admin=True)
    kb = confirm_kb(bool(data.get("vip_only")))
    if draft.poster_file_id:
        await target.answer_photo(draft.poster_file_id, caption=preview, reply_markup=kb)
    else:
        await target.answer(preview, reply_markup=kb)


@router.callback_query(AddMovie.confirm, F.data == "av:vip")
async def toggle_vip_draft(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    vip = not data.get("vip_only")
    await state.update_data(vip_only=vip)
    await call.message.edit_reply_markup(reply_markup=confirm_kb(vip))
    await call.answer()


@router.callback_query(AddMovie.confirm, F.data == "av:save")
async def save_movie(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    videos = _draft_videos(data)
    if len({v[3] for v in videos}) < len(videos):
        return await call.answer(
            "Bir nechta videoning sifati belgilanmagan. Yuqoridagi «Video saqlandi» xabarlarida sifatini tanlang.",
            show_alert=True,
        )
    code = data.get("code")
    if not code or await session.scalar(select(Movie.id).where(Movie.code == code)):
        code = await svc.new_code(session)   # ko'rsatilgan kod shu orada band bo'lib qolgan bo'lsa
    movie = None
    for _ in range(3):
        candidate = _draft_movie(data, code, preview=False)
        try:
            async with session.begin_nested():
                session.add(candidate)
                await session.flush()
            movie = candidate
            break
        except IntegrityError:   # kod UNIQUE: bir vaqtda boshqa kino shu kodni olgan bo'lsa — yangisi
            code = await svc.new_code(session)
    if movie is None:
        return await call.answer("Kod yaratib bo'lmadi, qayta urinib ko'ring", show_alert=True)
    if data["kind"] == "movie":
        for chat_id, message_id, unique_id, quality in videos:
            await svc.add_video(
                session, movie_id=movie.id, lang=data["video_lang"], quality=quality, chat_id=chat_id,
                message_id=message_id, unique_id=unique_id,
            )
    await log_action(session, call.from_user.id, "movie.create", "movie", movie.id, {"code": code, "type": movie.type})
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    link = await bot_link(call.bot, code)
    extra = "\n\n📺 Endi fasl va qismlarni qo'shing: kartadagi <b>📂 Fasl qo'shish</b> tugmasi." if movie.type == "series" else ""
    await call.message.answer(
        f"✅ <b>Saqlandi!</b>\n\n🔢 Kod: <code>{code}</code>\n🔗 Havola: {link}{extra}", reply_markup=section_kb()
    )
    await show_card(call.message, session, movie.id)
    await call.answer()


# ---------------------------------------------------------------- admin kartasi

async def _counts(session: AsyncSession, movie_id: int) -> tuple[int, int]:
    seasons = await session.scalar(select(func.count(Season.id)).where(Season.movie_id == movie_id))
    episodes = await session.scalar(
        select(func.count(Episode.id)).join(Season, Season.id == Episode.season_id).where(Season.movie_id == movie_id)
    )
    return seasons or 0, episodes or 0


def card_kb(movie: Movie) -> Markup:
    i = movie.id
    rows = [
        [
            Btn(text="✏️ Tahrirlash", callback_data=f"am:{i}:edit"),
            Btn(text=f"💎 VIP: {'✅' if movie.vip_only else '❌'}", callback_data=f"am:{i}:vip"),
        ]
    ]
    if movie.type == "movie":
        rows.append([Btn(text="🎞 Videolar (til, sifat)", callback_data=f"vfs:movie:{i}")])
    else:
        rows.append(
            [
                Btn(text="📂 Fasl qo'shish", callback_data=f"am:{i}:season"),
                Btn(text="📺 Fasllar / qismlar", callback_data=f"am:{i}:seasons"),
            ]
        )
    rows.append(
        [
            Btn(text="🙈 Yashirish" if movie.is_active else "👁 Faollashtirish", callback_data=f"am:{i}:active"),
            Btn(text="🗑 O'chirish", callback_data=f"am:{i}:del"),
        ]
    )
    return Markup(inline_keyboard=rows)


def files_summary(files: list[VideoFile]) -> str:
    """Masalan: «uz (480p, 720p), ru»."""
    out = []
    for lang in sorted({f.lang for f in files}):
        qs = [f"{q}p" for q in sorted(f.quality for f in files if f.lang == lang) if q]
        out.append(f"{lang} ({', '.join(qs)})" if qs else lang)
    return ", ".join(out) or "—"


async def show_card(target: Message, session: AsyncSession, movie_id: int, edit: bool = False) -> None:
    movie = await svc.get_movie(session, movie_id)
    if not movie:
        return await target.answer("😕 Topilmadi.")
    seasons, episodes = await _counts(session, movie.id)
    info = (
        f"🛠 <b>{title_for(movie, 'uz')}</b>\n"
        f"🔢 Kod: <code>{movie.code}</code> • {'📺 Serial' if movie.type == 'series' else '🎬 Kino'}\n"
        f"👁 Faol: {'✅' if movie.is_active else '🙈 yashirin'} • 💎 VIP: {'✅' if movie.vip_only else '❌'}\n"
        f"👀 Ko'rishlar: {movie.views}\n"
    )
    if movie.type == "movie":
        info += f"🎞 Videolar: {files_summary(movie.files)}\n"
    else:
        info += f"📂 Fasllar: {seasons} • ▶️ Qismlar: {episodes}\n"
    info += f"🔗 {await bot_link(target.bot, movie.code)}"
    if edit:
        await target.edit_text(info, reply_markup=card_kb(movie), disable_web_page_preview=True)
    else:
        await target.answer(info, reply_markup=card_kb(movie), disable_web_page_preview=True)


@router.message(text_is("am_find"))
async def find_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(FindMovie.code)
    await message.answer("🔢 Kino kodini yuboring:", reply_markup=cancel_kb())


@router.message(FindMovie.code, F.text)
async def find_code(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    if not text.isdigit():
        return await message.answer("⚠️ Faqat raqam yuboring.", reply_markup=cancel_kb())
    movie = await svc.get_movie_by_code(session, int(text), active_only=False)
    if not movie:
        return await message.answer("😕 Bunday kodli kino topilmadi.", reply_markup=cancel_kb())
    await state.clear()
    await show_card(message, session, movie.id)


def _parse(data: str) -> list[str]:
    return data.split(":")


@router.callback_query(F.data.regexp(r"^am:\d+:(card|vip|active|del|delok)$"))
async def card_actions(call: CallbackQuery, session: AsyncSession) -> None:
    _, movie_id, action = _parse(call.data)
    movie = await svc.get_movie(session, int(movie_id))
    if not movie:
        return await call.answer("Topilmadi", show_alert=True)
    if action == "vip":
        movie.vip_only = not movie.vip_only
        await log_action(session, call.from_user.id, "movie.vip", "movie", movie.id, {"vip": movie.vip_only})
    elif action == "active":
        movie.is_active = not movie.is_active
        await log_action(session, call.from_user.id, "movie.active", "movie", movie.id, {"active": movie.is_active})
    elif action == "del":
        kb = Markup(
            inline_keyboard=[
                [
                    Btn(text="✅ Ha, o'chirish", callback_data=f"am:{movie.id}:delok"),
                    Btn(text="🚫 Yo'q", callback_data=f"am:{movie.id}:card"),
                ]
            ]
        )
        await call.message.edit_text(
            f"⚠️ <b>{title_for(movie, 'uz')}</b> (kod {movie.code}) butunlay o'chiriladi. "
            "Fasllar, qismlar va videolar bog'lanishi ham yo'qoladi. Davom etasizmi?",
            reply_markup=kb,
        )
        return await call.answer()
    elif action == "delok":
        await session.execute(delete(Movie).where(Movie.id == movie.id))
        await log_action(session, call.from_user.id, "movie.delete", "movie", movie.id, {"code": movie.code})
        await call.message.edit_text(f"🗑 Kino (kod {movie.code}) o'chirildi.")
        return await call.answer()
    await session.flush()
    await show_card(call.message, session, movie.id, edit=True)
    await call.answer()


# ---------------------------------------------------------------- tahrirlash

@router.callback_query(F.data.regexp(r"^am:\d+:edit$"))
async def edit_menu(call: CallbackQuery) -> None:
    movie_id = _parse(call.data)[1]
    rows, row = [], []
    for field, label in EDIT_FIELDS.items():
        row.append(Btn(text=label, callback_data=f"ef:{movie_id}:{field}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([Btn(text="🔙 Orqaga", callback_data=f"am:{movie_id}:card")])
    await call.message.edit_text("✏️ Qaysi maydonni o'zgartiramiz?", reply_markup=Markup(inline_keyboard=rows))
    await call.answer()


@router.callback_query(F.data.startswith("ef:"))
async def edit_field(call: CallbackQuery, state: FSMContext) -> None:
    _, movie_id, field = _parse(call.data)
    await state.set_state(EditMovie.value)
    await state.update_data(movie_id=int(movie_id), field=field)
    hint = "\n\n<i>Maydonni tozalash uchun</i> <code>-</code> <i>yuboring.</i>" if field != "title_uz" else ""
    await call.message.answer(f"{PROMPTS[field]}{hint}", reply_markup=cancel_kb())
    await call.answer()


@router.message(EditMovie.value)
async def edit_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    field, movie_id = data["field"], data["movie_id"]
    movie = await svc.get_movie(session, movie_id)
    if not movie:
        await state.clear()
        return await message.answer("😕 Topilmadi.")
    if field == "poster":
        if message.photo:
            movie.poster_file_id = message.photo[-1].file_id
        elif (message.text or "").strip() == "-":
            movie.poster_file_id = None
        else:
            return await message.answer("⚠️ Rasm yuboring (yoki tozalash uchun -).", reply_markup=cancel_kb())
    else:
        text = (message.text or "").strip()
        if not text or text in MENU_TEXTS:
            return await message.answer("⚠️ Matn yuboring.", reply_markup=cancel_kb())
        if text == "-" and field != "title_uz":
            value = None
        elif field == "year":
            if not text.isdigit() or not 1900 <= int(text) <= 2100:
                return await message.answer("⚠️ Yilni to'g'ri kiriting.", reply_markup=cancel_kb())
            value = int(text)
        else:
            value = text
        setattr(movie, field, value)
    await log_action(session, message.from_user.id, "movie.edit", "movie", movie.id, {"field": field})
    await session.flush()
    await state.clear()
    await message.answer("✅ Saqlandi.", reply_markup=section_kb())
    await show_card(message, session, movie.id)


# ---------------------------------------------------------------- videolar: til va sifat

async def show_files(target: Message, session: AsyncSession, kind: str, owner_id: int, edit: bool = False) -> None:
    """Kino yoki qismning barcha videolari. kind: movie | episode."""
    owner = await (svc.get_movie(session, owner_id) if kind == "movie" else svc.get_episode(session, owner_id))
    if not owner:
        return await target.answer("😕 Topilmadi.")
    files = sorted(owner.files, key=lambda f: (f.lang, f.quality))
    rows = [[Btn(text=f"{LANG_LABEL[f.lang]} • {quality_name(f.quality)}", callback_data=f"vf:{f.id}")] for f in files]
    rows.append([Btn(text="➕ Video qo'shish", callback_data=f"am:{owner_id}:var" if kind == "movie" else f"aev:{owner_id}")])
    rows.append([Btn(text="🔙 Orqaga", callback_data=f"am:{owner_id}:card" if kind == "movie" else f"ae:{owner_id}")])
    name = title_for(owner, "uz") if kind == "movie" else f"{owner.season.number}-fasl, {owner.number}-qism"
    text = f"🎞 <b>{name}</b> — {len(files)} ta video\n\nSifatini o'zgartirish yoki o'chirish uchun videoni bosing 👇"
    if edit:
        await target.edit_text(text, reply_markup=Markup(inline_keyboard=rows))
    else:
        await target.answer(text, reply_markup=Markup(inline_keyboard=rows))


def _owner(f: VideoFile) -> tuple[str, int]:
    return ("movie", f.movie_id) if f.movie_id else ("episode", f.episode_id)


@router.callback_query(F.data.regexp(r"^vfs:(movie|episode):\d+$"))
async def files_open(call: CallbackQuery, session: AsyncSession) -> None:
    _, kind, owner_id = _parse(call.data)
    await show_files(call.message, session, kind, int(owner_id), edit=True)
    await call.answer()


async def _show_file(call: CallbackQuery, f: VideoFile) -> None:
    kind, owner_id = _owner(f)
    await call.message.edit_text(
        f"🎞 {LANG_LABEL[f.lang]} • <b>{quality_name(f.quality)}</b>\n\nSifatini belgilang 👇",
        reply_markup=Markup(
            inline_keyboard=[
                quality_row(f"vfq:{f.id}", f.quality),
                [Btn(text="🗑 O'chirish", callback_data=f"vfd:{f.id}"), Btn(text="🔙 Orqaga", callback_data=f"vfs:{kind}:{owner_id}")],
            ]
        ),
    )


@router.callback_query(F.data.regexp(r"^vf:\d+$"))
async def file_open(call: CallbackQuery, session: AsyncSession) -> None:
    f = await session.get(VideoFile, int(_parse(call.data)[1]))
    if not f:
        return await call.answer("Topilmadi", show_alert=True)
    await _show_file(call, f)
    await call.answer()


@router.callback_query(F.data.regexp(r"^vfq:\d+:\d+$"))
async def file_quality(call: CallbackQuery, session: AsyncSession) -> None:
    _, file_id, q = _parse(call.data)
    f, quality = await session.get(VideoFile, int(file_id)), int(q)
    if not f:
        return await call.answer("Topilmadi", show_alert=True)
    if f.quality == quality:
        return await call.answer()
    kind, owner_id = _owner(f)
    if await svc.find_video(session, **{f"{kind}_id": owner_id}, lang=f.lang, quality=quality):
        return await call.answer(f"Bu tilda {quality}p video allaqachon bor", show_alert=True)
    f.quality = quality
    await session.flush()
    await log_action(session, call.from_user.id, "video.quality", kind, owner_id, {"lang": f.lang, "quality": quality})
    await _show_file(call, f)
    await call.answer(f"✅ {quality}p")


@router.callback_query(F.data.regexp(r"^vfd:\d+(:ok)?$"))
async def file_delete(call: CallbackQuery, session: AsyncSession) -> None:
    parts = _parse(call.data)
    f = await session.get(VideoFile, int(parts[1]))
    if not f:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha, o'chirish", callback_data=f"vfd:{f.id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"vf:{f.id}")]])
        await call.message.edit_text(
            f"⚠️ {LANG_LABEL[f.lang]} • {quality_name(f.quality)} video botdan o'chirilsinmi?\n(Storage kanaldagi post qoladi.)",
            reply_markup=kb,
        )
        return await call.answer()
    kind, owner_id = _owner(f)
    await log_action(session, call.from_user.id, "video.delete", kind, owner_id, {"lang": f.lang, "quality": f.quality})
    await session.execute(delete(VideoFile).where(VideoFile.id == f.id))
    await call.answer("🗑 O'chirildi")
    await show_files(call.message, session, kind, owner_id, edit=True)


@router.callback_query(F.data.regexp(r"^am:\d+:var$"))
@router.callback_query(F.data.startswith("aev:"))
async def variant_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddVariant.lang)
    await state.update_data(target="episode" if call.data.startswith("aev:") else "movie", target_id=int(_parse(call.data)[1]))
    await call.message.answer("🌐 Qo'shiladigan video qaysi tilda?", reply_markup=lang_pick_kb("avl"))
    await call.answer()


VARIANT_DONE = [Btn(text="✅ Tugatish", callback_data="avdone")]


@router.callback_query(AddVariant.lang, F.data.startswith("avl:"))
async def variant_lang(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(lang=_parse(call.data)[1])
    await state.set_state(AddVariant.video)
    await call.message.edit_text(
        "🎞 Videoni yuboring (yoki storage kanaldan forward qiling). Bir nechta sifatini ketma-ket yuborsangiz ham bo'ladi.\n\n"
        "Sifatni bot o'zi aniqlaydi. Shu til va sifatda video bor bo'lsa — almashtiriladi.",
        reply_markup=cancel_kb(),
    )
    await call.answer()


async def _save_variant(
    target: Message, state: FSMContext, session: AsyncSession, admin_id: int, video: list, quality: int, note: str = ""
) -> None:
    data = await state.get_data()
    chat_id, message_id, unique_id = video
    _, replaced = await svc.add_video(
        session, **{f"{data['target']}_id": data["target_id"]}, lang=data["lang"], quality=quality,
        chat_id=chat_id, message_id=message_id, unique_id=unique_id,
    )
    await log_action(
        session, admin_id, "video.variant", data["target"], data["target_id"], {"lang": data["lang"], "quality": quality}
    )
    await state.update_data(pending=None)
    await target.answer(
        f"✅ {LANG_LABEL[data['lang']]} • <b>{quality_name(quality)}</b> saqlandi{' (eskisi almashtirildi)' if replaced else ''}.{note}\n\n"
        "Yana video yuboring yoki tugating 👇",
        reply_markup=Markup(inline_keyboard=[VARIANT_DONE]),
    )


@router.message(AddVariant.video)
async def variant_video(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    if message.text and message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Jarayon yakunlandi. Tugmani qayta bosing.", reply_markup=section_kb())
    if data.get("pending"):
        return await message.answer("👆 Avval oldingi videoning sifatini tanlang, keyin buni qayta yuboring.")
    if not is_video_message(message):
        return await message.answer("⚠️ Iltimos, video yuboring.", reply_markup=Markup(inline_keyboard=[VARIANT_DONE]))
    try:
        stored = await store_video(message.bot, session, message)
    except StorageError as e:
        return await message.answer(f"❌ {e}", reply_markup=cancel_kb())
    video = [stored.chat_id, stored.message_id, stored.unique_id]
    note = FALLBACK_NOTE if stored.fallback else ""
    quality = detect_quality(message)
    if quality:
        return await _save_variant(message, state, session, message.from_user.id, video, quality, note)
    # Sifat aniqlanmadi (fayl sifatida yuborilgan): eski videoni bilmasdan almashtirib qo'ymaslik uchun so'raymiz
    await state.update_data(pending=video)
    await message.answer(
        f"❓ Bu videoning sifatini aniqlab bo'lmadi. Tanlang 👇{note}",
        reply_markup=Markup(inline_keyboard=[quality_row("avp", -1), [Btn(text="🤷 Belgilamaslik", callback_data="avp:0")]]),
    )


@router.callback_query(AddVariant.video, F.data.startswith("avp:"))
async def variant_quality(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    pending = (await state.get_data()).get("pending")
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer()
    if pending:
        await _save_variant(call.message, state, session, call.from_user.id, pending, int(_parse(call.data)[1]))


@router.callback_query(AddVariant.video, F.data == "avdone")
async def variant_done(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer()
    await show_files(call.message, session, data["target"], data["target_id"])


# ---------------------------------------------------------------- fasllar va qismlar

@router.callback_query(F.data.regexp(r"^am:\d+:season$"))
async def season_add(call: CallbackQuery, session: AsyncSession) -> None:
    movie_id = int(_parse(call.data)[1])
    season = await svc.add_season(session, movie_id)
    await log_action(session, call.from_user.id, "season.create", "season", season.id)
    await call.answer(f"✅ {season.number}-fasl qo'shildi")
    await show_seasons(call.message, session, movie_id, edit=False)


@router.callback_query(F.data.regexp(r"^am:\d+:seasons$"))
async def seasons_open(call: CallbackQuery, session: AsyncSession) -> None:
    await show_seasons(call.message, session, int(_parse(call.data)[1]), edit=True)
    await call.answer()


async def show_seasons(target: Message, session: AsyncSession, movie_id: int, edit: bool) -> None:
    seasons = await svc.list_seasons(session, movie_id)
    rows, row = [], []
    for s in seasons:
        row.append(Btn(text=f"📺 {s.number}-fasl", callback_data=f"as:{s.id}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([Btn(text="📂 Fasl qo'shish", callback_data=f"am:{movie_id}:season")])
    rows.append([Btn(text="🔙 Orqaga", callback_data=f"am:{movie_id}:card")])
    text = "📺 <b>Fasllar</b>\n" + ("Faslni tanlang 👇" if seasons else "Hali fasl yo'q. Avval fasl qo'shing.")
    if edit:
        await target.edit_text(text, reply_markup=Markup(inline_keyboard=rows))
    else:
        await target.answer(text, reply_markup=Markup(inline_keyboard=rows))


@router.callback_query(F.data.regexp(r"^as:\d+$"))
async def season_open(call: CallbackQuery, session: AsyncSession) -> None:
    await show_season(call.message, session, int(_parse(call.data)[1]), edit=True)
    await call.answer()


async def show_season(target: Message, session: AsyncSession, season_id: int, edit: bool) -> None:
    season = await svc.get_season(session, season_id)
    if not season:
        return await target.answer("😕 Topilmadi.")
    eps = sorted(season.episodes, key=lambda e: e.number)
    rows, row = [], []
    for e in eps:
        row.append(Btn(text=f"{'💎' if e.vip_only else '▶️'} {e.number}", callback_data=f"ae:{e.id}"))
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([Btn(text="➕ Qism(lar) qo'shish", callback_data=f"ase:{season.id}")])
    rows.append(
        [
            Btn(text="🗑 Faslni o'chirish", callback_data=f"asdel:{season.id}"),
            Btn(text="🔙 Orqaga", callback_data=f"am:{season.movie_id}:seasons"),
        ]
    )
    text = f"📺 <b>{season.number}-fasl</b> — {len(eps)} ta qism"
    if edit:
        await target.edit_text(text, reply_markup=Markup(inline_keyboard=rows))
    else:
        await target.answer(text, reply_markup=Markup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("asdel:"))
async def season_delete(call: CallbackQuery, session: AsyncSession) -> None:
    season = await svc.get_season(session, int(_parse(call.data)[1]))
    if not season:
        return await call.answer("Topilmadi", show_alert=True)
    movie_id = season.movie_id
    await session.execute(delete(Season).where(Season.id == season.id))
    await log_action(session, call.from_user.id, "season.delete", "season", season.id)
    await call.answer("🗑 Fasl o'chirildi")
    await show_seasons(call.message, session, movie_id, edit=True)


def episodes_prompt_kb(lang: str) -> Markup:
    other = "ru" if lang == "uz" else "uz"
    return Markup(
        inline_keyboard=[
            [Btn(text=f"🔁 {LANG_LABEL[other]} tiliga o'tish", callback_data=f"ael:{other}")],
            [Btn(text="✅ Tugatish", callback_data="aedone")],
        ]
    )


@router.callback_query(F.data.startswith("ase:"))
async def episodes_add_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddEpisodes.video)
    await state.update_data(season_id=int(_parse(call.data)[1]), lang="uz")
    await call.message.answer(
        "🎞 Qismlarni <b>ketma-ket</b> yuboring (har video yangi qism bo'ladi).\n"
        f"Hozirgi til: {LANG_LABEL['uz']}\n\n"
        "💡 Katta fayllarni storage kanalga yuklab, postlarni forward qilsangiz ham bo'ladi.",
        reply_markup=episodes_prompt_kb("uz"),
    )
    await call.answer()


@router.callback_query(AddEpisodes.video, F.data.startswith("ael:"))
async def episodes_lang(call: CallbackQuery, state: FSMContext) -> None:
    lang = _parse(call.data)[1]
    await state.update_data(lang=lang)
    await call.message.edit_text(
        f"🎞 Qismlarni yuboring. Hozirgi til: {LANG_LABEL[lang]}", reply_markup=episodes_prompt_kb(lang)
    )
    await call.answer()


@router.callback_query(AddEpisodes.video, F.data == "aedone")
async def episodes_done(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer()
    await show_season(call.message, session, data["season_id"], edit=False)


@router.message(AddEpisodes.video)
async def episodes_video(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    if not is_video_message(message):
        return await message.answer("⚠️ Video yuboring yoki ✅ Tugatish tugmasini bosing.")
    try:
        stored = await store_video(message.bot, session, message)
    except StorageError as e:
        return await message.answer(f"❌ {e}")
    episode = await svc.add_episode(session, data["season_id"])
    quality = detect_quality(message)
    await svc.add_video(
        session, episode_id=episode.id, lang=data["lang"], quality=quality, chat_id=stored.chat_id, message_id=stored.message_id,
        unique_id=stored.unique_id,
    )
    await log_action(session, message.from_user.id, "episode.create", "episode", episode.id)
    await message.answer(f"✅ {episode.number}-qism saqlandi ({LANG_LABEL[data['lang']]}{f', {quality}p' if quality else ''}){FALLBACK_NOTE if stored.fallback else ''}")


@router.callback_query(F.data.regexp(r"^ae:\d+$"))
async def episode_open(call: CallbackQuery, session: AsyncSession) -> None:
    await show_episode(call.message, session, int(_parse(call.data)[1]), edit=True)
    await call.answer()


async def show_episode(target: Message, session: AsyncSession, episode_id: int, edit: bool = False) -> None:
    ep = await svc.get_episode(session, episode_id)
    if not ep:
        return await target.answer("😕 Topilmadi.")
    text = (
        f"▶️ <b>{ep.season.number}-fasl, {ep.number}-qism</b>\n"
        f"🎞 Videolar: {files_summary(ep.files)}\n💎 VIP: {'✅' if ep.vip_only else '❌'}"
    )
    kb = Markup(
        inline_keyboard=[
            [Btn(text="🎞 Videolar", callback_data=f"vfs:episode:{ep.id}"), Btn(text="💎 VIP", callback_data=f"aevip:{ep.id}")],
            [Btn(text="🗑 O'chirish", callback_data=f"aedel:{ep.id}"), Btn(text="🔙 Orqaga", callback_data=f"as:{ep.season_id}")],
        ]
    )
    if edit:
        await target.edit_text(text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("aevip:"))
async def episode_vip(call: CallbackQuery, session: AsyncSession) -> None:
    ep = await svc.get_episode(session, int(_parse(call.data)[1]))
    if not ep:
        return await call.answer("Topilmadi", show_alert=True)
    ep.vip_only = not ep.vip_only
    await log_action(session, call.from_user.id, "episode.vip", "episode", ep.id, {"vip": ep.vip_only})
    await session.flush()
    await show_episode(call.message, session, ep.id, edit=True)
    await call.answer()


@router.callback_query(F.data.startswith("aedel:"))
async def episode_delete(call: CallbackQuery, session: AsyncSession) -> None:
    ep = await svc.get_episode(session, int(_parse(call.data)[1]))
    if not ep:
        return await call.answer("Topilmadi", show_alert=True)
    season_id = ep.season_id
    await session.execute(delete(Episode).where(Episode.id == ep.id))
    await log_action(session, call.from_user.id, "episode.delete", "episode", ep.id)
    await call.answer("🗑 Qism o'chirildi")
    await show_season(call.message, session, season_id, edit=True)
