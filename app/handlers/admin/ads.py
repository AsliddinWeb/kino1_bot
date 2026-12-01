"""Admin: reklamalar (matnlar faqat o'zbekcha)."""
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Ad, AdClick, AdView
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services.ads import PLACEMENTS, STATUS_LABEL
from app.services.audit import log_action
from app.services.storage import NO_STORAGE, StorageError, copy_to_storage
from app.states.admin import AddAd, EditAd
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

router = Router(name="admin_ads")
router.message.filter(HasPerm("ads"))
router.callback_query.filter(HasPerm("ads"))

LANG_LABEL = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "all": "🌐 Hammasi"}


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "ad_add")), KeyboardButton(text=t("uz", "ad_list"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb(skip: bool = False) -> Markup:
    row = [Btn(text="🚫 Bekor qilish", callback_data="adcancel")]
    return Markup(inline_keyboard=[row])


def parse_buttons(text: str) -> list[dict] | str:
    """Har qatorda «Matn | https://havola». Xato bo'lsa — xato matni (str)."""
    result = []
    for line in text.strip().splitlines():
        if "|" not in line:
            return f"«{line}» qatorida | belgisi yo'q. Format: Matn | https://havola"
        label, url = (x.strip() for x in line.split("|", 1))
        if not label or not url.startswith(("http://", "https://", "tg://")):
            return f"«{line}» noto'g'ri. Havola http(s):// bilan boshlanishi kerak."
        result.append({"text": label[:64], "url": url})
    if len(result) > 5:
        return "Tugmalar 5 tadan oshmasligi kerak."
    return result


def direct_markup(buttons: list[dict] | None) -> Markup | None:
    rows = [[Btn(text=b["text"], url=b["url"])] for b in buttons or []]
    return Markup(inline_keyboard=rows) if rows else None


def parse_int(text: str, lo: int, hi: int) -> int | None:
    t_ = text.strip().replace(" ", "")
    return int(t_) if t_.isdigit() and lo <= int(t_) <= hi else None


@router.message(text_is("adm_ads"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("📣 <b>Reklamalar</b>", reply_markup=section_kb())
    await show_list(message, session)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "adcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- ro'yxat, karta, statistika

@router.message(text_is("ad_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    ads = list((await session.scalars(select(Ad).order_by(Ad.id.desc()).limit(40))).all())
    if not ads:
        text, markup = "📭 Reklamalar yo'q. <b>➕ Reklama qo'shish</b> tugmasini bosing.", None
    else:
        text = "📋 <b>Reklamalar:</b>\n\n" + "\n".join(
            f"{STATUS_LABEL[a.status][:2]} <b>{esc(a.title)}</b> — {PLACEMENTS[a.placement]} • 👁 {a.views}" for a in ads
        )
        markup = Markup(inline_keyboard=[[Btn(text=f"{STATUS_LABEL[a.status][:2]} {a.title}", callback_data=f"adc:{a.id}")] for a in ads])
    if edit:
        await target.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


def card_text(a: Ad) -> str:
    limit = f"{a.views}/{a.max_views}" if a.max_views else f"{a.views}/∞"
    until = fmt_dt(a.ends_at, with_time=False) if a.ends_at else "muddatsiz"
    return (
        f"📣 <b>{esc(a.title)}</b> (#{a.id})\n"
        f"📶 Holat: {STATUS_LABEL[a.status]}\n"
        f"📍 Joyi: {PLACEMENTS[a.placement]}\n"
        f"🌐 Til: {LANG_LABEL.get(a.lang, a.lang)}\n"
        f"👁 Ko'rsatilgan: {limit}\n"
        f"⏳ Tugash: {until}\n"
        f"🔁 Har {a.freq_every_n}-imkoniyatda • kuniga ≤ {a.freq_per_day or '∞'} • og'irlik {a.weight}\n"
        f"🔘 Tugmalar: {len(a.buttons or [])}"
    )


def card_kb(a: Ad) -> Markup:
    i = a.id
    return Markup(
        inline_keyboard=[
            [
                Btn(text="⏸ To'xtatish" if a.status == "active" else "▶️ Yoqish", callback_data=f"adt:{i}"),
                Btn(text="👁 Ko'rish", callback_data=f"adv:{i}"),
            ],
            [Btn(text="📊 Statistika", callback_data=f"adst:{i}"), Btn(text="✏️ Tahrirlash", callback_data=f"ade:{i}")],
            [Btn(text="🗑 O'chirish", callback_data=f"add:{i}"), Btn(text="🔙 Orqaga", callback_data="adlist")],
        ]
    )


async def show_card(target: Message, session: AsyncSession, ad_id: int, edit: bool = True) -> None:
    a = await session.get(Ad, ad_id)
    if not a:
        return await target.edit_text("😕 Topilmadi.")
    send = target.edit_text if edit else target.answer
    await send(card_text(a), reply_markup=card_kb(a))


@router.callback_query(F.data == "adlist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, edit=True)
    await call.answer()


@router.callback_query(F.data.regexp(r"^adc:\d+$"))
async def open_card(call: CallbackQuery, session: AsyncSession) -> None:
    await show_card(call.message, session, int(call.data.split(":")[1]))
    await call.answer()


@router.callback_query(F.data.startswith("adt:"))
async def toggle(call: CallbackQuery, session: AsyncSession) -> None:
    a = await session.get(Ad, int(call.data.split(":")[1]))
    if not a:
        return await call.answer("Topilmadi", show_alert=True)
    if a.status == "active":
        a.status = "paused"
    else:
        exhausted = a.max_views is not None and a.views >= a.max_views
        expired = a.ends_at is not None and a.ends_at <= datetime.now(timezone.utc)
        if exhausted or expired:
            return await call.answer("Limit yoki muddat tugagan. Avval ✏️ Tahrirlash orqali oshiring.", show_alert=True)
        a.status = "active"
    await log_action(session, call.from_user.id, "ad.toggle", "ad", a.id, {"status": a.status})
    await session.flush()
    await show_card(call.message, session, a.id)
    await call.answer()


@router.callback_query(F.data.startswith("adv:"))
async def preview(call: CallbackQuery, session: AsyncSession) -> None:
    a = await session.get(Ad, int(call.data.split(":")[1]))
    if not a:
        return await call.answer("Topilmadi", show_alert=True)
    await call.answer()
    if a.placement == "card":
        return await call.message.answer("📌 Bu reklama faqat kino kartasi ostidagi tugmalardan iborat:", reply_markup=direct_markup(a.buttons))
    try:
        await call.bot.copy_message(call.message.chat.id, a.content_chat_id, a.content_message_id, reply_markup=direct_markup(a.buttons))
    except TelegramAPIError as e:
        await call.message.answer(f"❌ Reklama xabarini yuborib bo'lmadi: {e}")


@router.callback_query(F.data.startswith("adst:"))
async def stats(call: CallbackQuery, session: AsyncSession) -> None:
    ad_id = int(call.data.split(":")[1])
    a = await session.get(Ad, ad_id)
    if not a:
        return await call.answer("Topilmadi", show_alert=True)
    uniq_views = await session.scalar(select(func.count(func.distinct(AdView.user_id))).where(AdView.ad_id == ad_id)) or 0
    clicks = await session.scalar(select(func.count(AdClick.id)).where(AdClick.ad_id == ad_id)) or 0
    uniq_clicks = await session.scalar(select(func.count(func.distinct(AdClick.user_id))).where(AdClick.ad_id == ad_id)) or 0
    ctr = f"{clicks / a.views * 100:.1f}%" if a.views else "—"
    tracking = "" if settings.webhook_base_url else "\n⚠️ Bosishlar hisoblanmayapti (WEBHOOK_BASE_URL berilmagan)."
    left = f"\n⏳ Qolgan ko'rsatish: {max(a.max_views - a.views, 0)}" if a.max_views else ""
    await call.answer()
    await call.message.answer(
        f"📊 <b>{esc(a.title)}</b> statistikasi\n\n"
        f"👁 Ko'rsatishlar: <b>{a.views}</b> (noyob: {uniq_views})\n"
        f"👆 Bosishlar: <b>{clicks}</b> (noyob: {uniq_clicks})\n"
        f"📈 CTR: <b>{ctr}</b>{left}{tracking}"
    )


@router.callback_query(F.data.startswith("add:"))
async def delete_ad(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    a = await session.get(Ad, int(parts[1]))
    if not a:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha", callback_data=f"add:{a.id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"adc:{a.id}")]])
        await call.message.edit_text(f"⚠️ <b>{esc(a.title)}</b> o'chirilsinmi? Statistikasi ham yo'qoladi.", reply_markup=kb)
        return await call.answer()
    await session.execute(delete(Ad).where(Ad.id == a.id))
    await log_action(session, call.from_user.id, "ad.delete", "ad", a.id, {"title": a.title})
    await call.answer("🗑 O'chirildi")
    await show_list(call.message, session, edit=True)


# ---------------------------------------------------------------- tahrirlash

EDIT_FIELDS = {
    "title": "✏️ Nom", "max_views": "👁 Limit", "days": "⏳ Muddat (kun)", "every_n": "🔁 Har N-imkoniyat",
    "per_day": "📅 Kuniga limit", "weight": "⚖️ Og'irlik",
}


@router.callback_query(F.data.regexp(r"^ade:\d+$"))
async def edit_menu(call: CallbackQuery) -> None:
    ad_id = call.data.split(":")[1]
    rows, row = [], []
    for field, label in EDIT_FIELDS.items():
        row.append(Btn(text=label, callback_data=f"adef:{ad_id}:{field}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([Btn(text=LANG_LABEL[k], callback_data=f"adel:{ad_id}:{k}") for k in ("uz", "ru", "all")])
    rows.append([Btn(text="🔙 Orqaga", callback_data=f"adc:{ad_id}")])
    await call.message.edit_text("✏️ Nimani o'zgartiramiz?", reply_markup=Markup(inline_keyboard=rows))
    await call.answer()


@router.callback_query(F.data.startswith("adel:"))
async def edit_lang(call: CallbackQuery, session: AsyncSession) -> None:
    _, ad_id, lang = call.data.split(":")
    a = await session.get(Ad, int(ad_id))
    if not a:
        return await call.answer("Topilmadi", show_alert=True)
    a.lang = lang
    await log_action(session, call.from_user.id, "ad.edit", "ad", a.id, {"field": "lang"})
    await session.flush()
    await show_card(call.message, session, a.id)
    await call.answer("✅ Saqlandi")


@router.callback_query(F.data.startswith("adef:"))
async def edit_field(call: CallbackQuery, state: FSMContext) -> None:
    _, ad_id, field = call.data.split(":")
    await state.set_state(EditAd.value)
    await state.update_data(ad_id=int(ad_id), field=field)
    hints = {
        "title": "✏️ Yangi nomni yuboring:",
        "max_views": "👁 Yangi ko'rsatish limitini yuboring (raqam yoki <code>-</code> — cheksiz):",
        "days": "⏳ Bugundan boshlab necha kun amal qilsin? (raqam yoki <code>-</code> — muddatsiz):",
        "every_n": "🔁 Har nechanchi imkoniyatda ko'rsatilsin? (1–50):",
        "per_day": "📅 Bir foydalanuvchiga kuniga ko'pi bilan necha marta? (raqam yoki <code>-</code> — cheksiz):",
        "weight": "⚖️ Og'irlik (1–10; kattaroq — tez-tez ko'rsatiladi):",
    }
    await call.message.answer(hints[field], reply_markup=cancel_kb())
    await call.answer()


@router.message(EditAd.value, F.text)
async def edit_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    data = await state.get_data()
    a = await session.get(Ad, data["ad_id"])
    field = data["field"]
    if not a:
        await state.clear()
        return await message.answer("😕 Topilmadi.")
    retry = cancel_kb()
    if field == "title":
        a.title = text[:128]
    elif field in ("max_views", "per_day", "days"):
        value = None if text == "-" else parse_int(text, 1, 100_000_000)
        if text != "-" and value is None:
            return await message.answer("⚠️ Raqam yoki - yuboring.", reply_markup=retry)
        if field == "max_views":
            a.max_views = value
            if a.status == "finished" and (value is None or a.views < value):
                a.status = "paused"  # limit oshirildi — qayta yoqish mumkin
        elif field == "per_day":
            a.freq_per_day = value
        else:
            a.ends_at = datetime.now(timezone.utc) + timedelta(days=value) if value else None
            if a.status == "finished" and (a.ends_at is None or a.ends_at > datetime.now(timezone.utc)):
                if a.max_views is None or a.views < a.max_views:
                    a.status = "paused"
    else:
        lo, hi = (1, 50) if field == "every_n" else (1, 10)
        value = parse_int(text, lo, hi)
        if value is None:
            return await message.answer(f"⚠️ {lo}–{hi} oralig'ida raqam yuboring.", reply_markup=retry)
        if field == "every_n":
            a.freq_every_n = value
        else:
            a.weight = value
    await log_action(session, message.from_user.id, "ad.edit", "ad", a.id, {"field": field})
    await session.flush()
    await state.clear()
    await message.answer("✅ Saqlandi.", reply_markup=section_kb())
    await show_card(message, session, a.id, edit=False)


# ---------------------------------------------------------------- qo'shish

@router.message(text_is("ad_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddAd.title)
    await message.answer("✏️ Reklama nomini yuboring (faqat sizga ko'rinadi, masalan: <i>Kanal X reklamasi</i>):", reply_markup=cancel_kb())


@router.message(AddAd.title, F.text)
async def add_title(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    await state.update_data(title=text[:128])
    await state.set_state(AddAd.placement)
    kb = Markup(
        inline_keyboard=[[Btn(text=label, callback_data=f"adp:{key}")] for key, label in PLACEMENTS.items()]
        + [[Btn(text="🚫 Bekor qilish", callback_data="adcancel")]]
    )
    await message.answer(
        "📍 Reklama qayerda ko'rsatilsin?\n\n"
        "🎬 <b>Kinodan keyin</b> — video yuborilgach xabar bo'lib keladi\n"
        "🏠 <b>Menyuda</b> — /start dan keyin\n"
        "📌 <b>Kino kartasida</b> — karta ostida sponsor tugmasi (xabarsiz, faqat tugmalar)",
        reply_markup=kb,
    )


@router.callback_query(AddAd.placement, F.data.startswith("adp:"))
async def add_placement(call: CallbackQuery, state: FSMContext) -> None:
    placement = call.data.split(":")[1]
    await state.update_data(placement=placement)
    await call.answer()
    if placement == "card":
        await state.set_state(AddAd.buttons)
        await call.message.edit_text(
            "🔘 Sponsor tugmalarini yuboring (har qatorda bittadan):\n<code>Matn | https://havola</code>\n(kamida 1 ta, ko'pi bilan 5 ta)",
            reply_markup=cancel_kb(),
        )
    else:
        await state.set_state(AddAd.content)
        await call.message.edit_text(
            "📨 Reklama postini yuboring — matn, rasm, video yoki GIF (qanday bo'lsa, shunday ko'rsatiladi):",
            reply_markup=cancel_kb(),
        )


async def store_content(message: Message, session: AsyncSession) -> tuple[int, int]:
    """Reklama postini storage kanalga nusxalaydi (admin chatidan o'chib ketmasligi uchun)."""
    try:
        channel, message_id, _ = await copy_to_storage(message.bot, session, message)
        return channel.chat_id, message_id
    except StorageError as e:
        if NO_STORAGE not in str(e):
            raise  # kanallar bor, lekin hech biriga ko'chirib bo'lmadi
    return message.chat.id, message.message_id  # storage kanal yo'q: admin chatidagi xabar


@router.message(AddAd.content)
async def add_content(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text and (message.text.strip() in MENU_TEXTS or message.text.startswith("/")):
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    try:
        chat_id, message_id = await store_content(message, session)
    except (StorageError, TelegramAPIError) as e:
        return await message.answer(f"❌ Postni saqlab bo'lmadi: {e}", reply_markup=cancel_kb())
    await state.update_data(content=[chat_id, message_id])
    await state.set_state(AddAd.buttons)
    await message.answer(
        "🔘 Tugmalarni yuboring (har qatorda bittadan):\n<code>Matn | https://havola</code>\n"
        "Tugma kerak bo'lmasa <code>-</code> yuboring (ko'pi bilan 5 ta).",
        reply_markup=cancel_kb(),
    )


@router.message(AddAd.buttons, F.text)
async def add_buttons(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    data = await state.get_data()
    if text == "-":
        if data["placement"] == "card":
            return await message.answer("⚠️ Kartadagi reklama uchun kamida 1 ta tugma kerak.", reply_markup=cancel_kb())
        buttons = []
    else:
        buttons = parse_buttons(text)
        if isinstance(buttons, str):
            return await message.answer(f"⚠️ {buttons}", reply_markup=cancel_kb())
    await state.update_data(buttons=buttons)
    await state.set_state(AddAd.lang)
    kb = Markup(
        inline_keyboard=[
            [Btn(text=label, callback_data=f"adl:{key}") for key, label in LANG_LABEL.items()],
            [Btn(text="🚫 Bekor qilish", callback_data="adcancel")],
        ]
    )
    await message.answer("🌐 Qaysi til foydalanuvchilariga ko'rsatilsin?", reply_markup=kb)


@router.callback_query(AddAd.lang, F.data.startswith("adl:"))
async def add_lang(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(lang=call.data.split(":")[1])
    await state.set_state(AddAd.max_views)
    await call.answer()
    await call.message.edit_text(
        "👁 Jami necha marta ko'rsatilsin? (raqam yoki <code>-</code> — cheksiz):", reply_markup=cancel_kb()
    )


async def _number_step(message: Message, state: FSMContext, key: str, lo: int, hi: int, default, next_state, prompt: str):
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    value = default if text == "-" else parse_int(text, lo, hi)
    if value is None and text != "-":
        return await message.answer(f"⚠️ {lo}–{hi} oralig'ida raqam yoki - yuboring.", reply_markup=cancel_kb())
    await state.update_data(**{key: value})
    await state.set_state(next_state)
    await message.answer(prompt, reply_markup=cancel_kb())


@router.message(AddAd.max_views, F.text)
async def add_max_views(message: Message, state: FSMContext) -> None:
    await _number_step(message, state, "max_views", 1, 100_000_000, None, AddAd.days,
                       "⏳ Necha kun amal qilsin? (raqam yoki <code>-</code> — muddatsiz):")


@router.message(AddAd.days, F.text)
async def add_days(message: Message, state: FSMContext) -> None:
    await _number_step(message, state, "days", 1, 3650, None, AddAd.every_n,
                       "🔁 Har nechanchi imkoniyatda ko'rsatilsin? (1–50, <code>-</code> = har safar):")


@router.message(AddAd.every_n, F.text)
async def add_every_n(message: Message, state: FSMContext) -> None:
    await _number_step(message, state, "every_n", 1, 50, 1, AddAd.per_day,
                       "📅 Bir foydalanuvchiga kuniga ko'pi bilan necha marta? (raqam yoki <code>-</code> — cheksiz):")


@router.message(AddAd.per_day, F.text)
async def add_per_day(message: Message, state: FSMContext) -> None:
    await _number_step(message, state, "per_day", 1, 1000, None, AddAd.weight,
                       "⚖️ Og'irlik (1–10; bir nechta reklama bo'lsa kattaroq tez-tez chiqadi, <code>-</code> = 1):")


@router.message(AddAd.weight, F.text)
async def add_weight(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    value = 1 if text == "-" else parse_int(text, 1, 10)
    if value is None:
        return await message.answer("⚠️ 1–10 oralig'ida raqam yoki - yuboring.", reply_markup=cancel_kb())
    await state.update_data(weight=value)
    await state.set_state(AddAd.confirm)
    data = await state.get_data()
    if data["placement"] != "card":
        try:
            await message.bot.copy_message(
                message.chat.id, data["content"][0], data["content"][1], reply_markup=direct_markup(data.get("buttons"))
            )
        except TelegramAPIError:
            pass
    elif data.get("buttons"):
        await message.answer("📌 Kartadagi sponsor tugmalari:", reply_markup=direct_markup(data["buttons"]))
    days = data.get("days")
    summary = (
        "👀 <b>Tekshiring:</b>\n\n"
        f"📣 {esc(data['title'])}\n📍 {PLACEMENTS[data['placement']]}\n🌐 {LANG_LABEL[data['lang']]}\n"
        f"👁 Limit: {data.get('max_views') or 'cheksiz'}\n⏳ Muddat: {f'{days} kun' if days else 'muddatsiz'}\n"
        f"🔁 Har {data['every_n']}-imkoniyatda • kuniga ≤ {data.get('per_day') or '∞'} • og'irlik {data['weight']}"
    )
    kb = Markup(
        inline_keyboard=[
            [Btn(text="▶️ Faol qilib saqlash", callback_data="adsave:active")],
            [Btn(text="⏸ To'xtatilgan holda saqlash", callback_data="adsave:paused")],
            [Btn(text="🚫 Bekor qilish", callback_data="adcancel")],
        ]
    )
    await message.answer(summary, reply_markup=kb)


@router.callback_query(AddAd.confirm, F.data.startswith("adsave:"))
async def add_save(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    status = call.data.split(":")[1]
    d = await state.get_data()
    content = d.get("content") or [0, 0]
    ad = Ad(
        title=d["title"], content_chat_id=content[0], content_message_id=content[1], buttons=d.get("buttons") or None,
        placement=d["placement"], lang=d["lang"], status=status, max_views=d.get("max_views"),
        ends_at=datetime.now(timezone.utc) + timedelta(days=d["days"]) if d.get("days") else None,
        freq_every_n=d["every_n"], freq_per_day=d.get("per_day"), weight=d["weight"],
    )
    session.add(ad)
    await session.flush()
    await log_action(session, call.from_user.id, "ad.create", "ad", ad.id, {"title": ad.title, "placement": ad.placement})
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Reklama saqlandi ({STATUS_LABEL[status]}).", reply_markup=section_kb())
    await show_card(call.message, session, ad.id, edit=False)
    await call.answer()
