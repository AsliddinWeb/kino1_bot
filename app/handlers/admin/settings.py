"""Admin: bot sozlamalari — eslatma vaqtlari, to'lov muddati, aloqa, salomlashuv matni (matnlar faqat o'zbekcha)."""
import html
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.handlers.admin.system import PAYMENT_GROUP_HELLO
from app.locales import t
from app.scheduler.reminders import DEFAULT_LOG_RETENTION_DAYS, DEFAULT_PAY_EXPIRE_HOURS, DEFAULT_PAY_SCHEDULE
from app.services.audit import log_action
from app.services.settings_store import get_setting, reset_setting, set_setting
from app.states.admin import SettingEdit
from app.utils.text import esc

router = Router(name="admin_settings")
router.message.filter(HasPerm("settings"))
router.callback_query.filter(HasPerm("settings"))


def v_minutes(raw: str) -> tuple[str | None, str | None]:
    parts = [p for p in re.split(r"[,\s]+", raw.strip()) if p]
    if not parts or not all(p.isdigit() for p in parts):
        return None, "Daqiqalarni vergul bilan yuboring, masalan: 15,120,1440"
    values = sorted({int(p) for p in parts})
    if len(values) > 6 or values[0] < 1 or values[-1] > 10080:
        return None, "1 dan 10080 gacha (7 kun), ko'pi bilan 6 ta qiymat."
    return ",".join(map(str, values)), None


def v_hours(raw: str) -> tuple[str | None, str | None]:
    raw = raw.strip()
    return (raw, None) if raw.isdigit() and 1 <= int(raw) <= 720 else (None, "1 dan 720 gacha soat kiriting.")


def v_retention(raw: str) -> tuple[str | None, str | None]:
    raw = raw.strip()
    return (raw, None) if raw.isdigit() and 30 <= int(raw) <= 3650 else (None, "30 dan 3650 gacha kun kiriting.")


def v_chat(raw: str) -> tuple[str | None, str | None]:
    raw = raw.strip()
    if raw == "0" or re.fullmatch(r"-\d{5,}", raw):
        return raw, None
    return None, "Guruh ID sini yuboring (minus bilan boshlanadi, masalan -1001234567890) yoki 0 — shaxsiy chat."


def v_contact(raw: str) -> tuple[str | None, str | None]:
    raw = raw.strip()
    if re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{3,31}", raw) or re.fullmatch(r"https?://\S{4,60}", raw):
        return raw, None
    return None, "@username yoki https://... havola yuboring."


def v_welcome(raw: str) -> tuple[str | None, str | None]:
    raw = raw.strip()
    if not raw or len(raw) > 1000:
        return None, "Matn 1–1000 belgi bo'lishi kerak."
    try:
        raw.format(name="Ism")
    except (KeyError, IndexError, ValueError):
        return None, "Faqat <code>{name}</code> o'rinbosari ruxsat etiladi (boshqa { } belgilari bo'lmasin)."
    return raw, None


SETTINGS = {
    "remind_pay_minutes": (
        "⏰ To'lov eslatma vaqtlari", DEFAULT_PAY_SCHEDULE, v_minutes,
        "Chek yubormagan foydalanuvchiga to'lov yaratilganidan necha daqiqa o'tgach eslatma ketadi.\nVergul bilan, masalan: <code>15,120,1440</code>",
    ),
    "pay_expire_hours": (
        "⌛ To'lov muddati (soat)", str(DEFAULT_PAY_EXPIRE_HOURS), v_hours,
        "Chek yuborilmagan to'lov necha soatdan keyin bekor bo'ladi (promo limiti qaytariladi).",
    ),
    "log_retention_days": (
        "🧹 Statistika yozuvlari (kun)", str(DEFAULT_LOG_RETENTION_DAYS), v_retention,
        "Kino ko'rishlar va reklama ko'rsatish/bosish yozuvlari shuncha kundan keyin o'chiriladi (har kuni).\n"
        "Kinoning umumiy ko'rishlar soni va reklama hisoblagichi saqlanadi; faqat davr bo'yicha statistika "
        "uchun ishlatiladigan batafsil yozuvlar o'chadi.",
    ),
    "payment_chat_id": (
        "🧾 Cheklar guruhi (ID)", str(settings.payment_admin_chat_id or ""), v_chat,
        "Odatda qo'lda yozish shart emas: botni guruhga qo'shsangiz, bot o'zi «cheklar guruhi qilaymi?» deb so'raydi.\n"
        "<code>0</code> — cheklar superuserlarning shaxsiy chatiga tushadi. Bo'sh (standart) — .env dagi qiymat.",
    ),
    "support_contact": (
        "📞 Aloqa (@username)", settings.support_contact, v_contact,
        "«📞 Aloqa» tugmasi va xato xabarlarida ko'rsatiladi.",
    ),
    "text_welcome_uz": (
        "👋 Salomlashuv matni (uz)", "", v_welcome,
        "/start dan keyingi birinchi xabar. Foydalanuvchi ismi uchun <code>{name}</code> yozing. Bo'sh = standart matn.",
    ),
    "text_welcome_ru": (
        "👋 Salomlashuv matni (ru)", "", v_welcome,
        "Ruscha variant. Foydalanuvchi ismi uchun <code>{name}</code>. Bo'sh = standart matn.",
    ),
}


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="sgcancel")]])


async def menu(session: AsyncSession) -> tuple[str, Markup]:
    lines = ["⚙️ <b>Sozlamalar</b>\n"]
    rows = []
    for key, (label, default, _, _) in SETTINGS.items():
        value = await get_setting(session, key, default)
        shown = html.escape(value[:40] + ("…" if len(value) > 40 else "")) if value else "<i>standart</i>"
        lines.append(f"{label}: <code>{shown}</code>" if value else f"{label}: {shown}")
        rows.append([Btn(text=label, callback_data=f"sg:{key}")])
    lines.append("\n🤝 Referal bonusi: «🤝 Referal» bo'limida.")
    return "\n".join(lines), Markup(inline_keyboard=rows)


@router.message(text_is("adm_settings"))
async def open_settings(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    text, kb = await menu(session)
    await message.answer(text, reply_markup=kb)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"))


@router.callback_query(F.data == "sgcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Bekor qilindi")


@router.callback_query(F.data == "sglist")
async def back(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    text, kb = await menu(session)
    try:
        await call.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await call.answer()


@router.callback_query(F.data.regexp(r"^sg:\w+$"))
async def show(call: CallbackQuery, session: AsyncSession) -> None:
    key = call.data.split(":")[1]
    if key not in SETTINGS:
        return await call.answer()
    label, default, _, hint = SETTINGS[key]
    value = await get_setting(session, key, default)
    kb = Markup(
        inline_keyboard=[
            [Btn(text="✏️ O'zgartirish", callback_data=f"sge:{key}"), Btn(text="♻️ Standartga qaytarish", callback_data=f"sgr:{key}")],
            [Btn(text="🔙 Orqaga", callback_data="sglist")],
        ]
    )
    current = f"<code>{html.escape(value)}</code>" if value else "<i>standart matn</i>"
    await call.message.edit_text(f"{label}\n\n{hint}\n\n📌 Hozirgi: {current}", reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("sge:"))
async def edit_start(call: CallbackQuery, state: FSMContext) -> None:
    key = call.data.split(":")[1]
    if key not in SETTINGS:
        return await call.answer()
    await state.set_state(SettingEdit.value)
    await state.update_data(key=key)
    await call.message.answer(f"✏️ <b>{SETTINGS[key][0]}</b>\n\nYangi qiymatni yuboring:", reply_markup=cancel_kb())
    await call.answer()


@router.message(SettingEdit.value, F.text)
async def edit_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.")
    key = (await state.get_data())["key"]
    value, error = SETTINGS[key][2](message.text)
    if error:
        return await message.answer(f"⚠️ {error}", reply_markup=cancel_kb())
    if key == "payment_chat_id" and value != "0":
        try:  # bot shu guruhga yoza oladimi
            await message.bot.send_message(int(value), PAYMENT_GROUP_HELLO)
        except TelegramAPIError as e:
            return await message.answer(
                f"⚠️ Guruhga xabar yuborib bo'lmadi: {esc(e.message)}\nBot guruhda a'zo ekanini tekshiring.",
                reply_markup=cancel_kb(),
            )
    if key.startswith("text_welcome_"):
        # Matn HTML sifatida yuboriladi: noto'g'ri teg yoki yolg'iz < & bo'lsa, /start hammaga ishlamay qolardi
        try:
            await message.answer("👀 <b>Ko'rinishi:</b>\n\n" + value.format(name=esc(message.from_user.full_name)))
        except TelegramBadRequest as e:
            return await message.answer(
                f"⚠️ Matnni Telegram qabul qilmadi: {esc(e.message)}\n"
                "<code>&lt;</code>, <code>&gt;</code>, <code>&amp;</code> belgilarini ishlatmang yoki tegni to'g'ri yopib yozing "
                "(masalan <code>&lt;b&gt;qalin&lt;/b&gt;</code>).",
                reply_markup=cancel_kb(),
            )
    await set_setting(session, key, value)
    await log_action(session, message.from_user.id, "setting.edit", "setting", key, {"value": value[:80]})
    await state.clear()
    await message.answer("✅ Saqlandi.")
    text, kb = await menu(session)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("sgr:"))
async def reset(call: CallbackQuery, session: AsyncSession) -> None:
    key = call.data.split(":")[1]
    if key not in SETTINGS:
        return await call.answer()
    await reset_setting(session, key)
    await log_action(session, call.from_user.id, "setting.reset", "setting", key)
    await call.answer("♻️ Standart qiymat tiklandi")
    text, kb = await menu(session)
    await call.message.edit_text(text, reply_markup=kb)
