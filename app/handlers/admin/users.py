"""Admin: foydalanuvchilarni topish, VIP berish/olish, xabar yuborish, tarix (matnlar faqat o'zbekcha)."""
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Movie, Payment, Plan, Referral, User, ViewLog
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services.audit import log_action
from app.services.bans import get_active_ban
from app.services.lookup import PICK_TEXT, PICK_USER, not_found_text, pick_button, resolve_user
from app.services.roles import has_permission, is_admin
from app.services.vip import grant_days, money
from app.states.admin import FindUser, UserMessage
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

router = Router(name="admin_users")
router.message.filter(HasPerm("users"))
router.callback_query.filter(HasPerm("users"))

STATUS = {"created": "🕓", "waiting_review": "⏳", "approved": "✅", "rejected": "❌", "cancelled": "🚫", "expired": "⌛"}


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "us_find")), KeyboardButton(text=t("uz", "us_vip"))],
            [pick_button(PICK_USER)],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="uscancel")]])


@router.message(text_is("adm_users"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    total = await session.scalar(select(func.count(User.id))) or 0
    now = datetime.now(timezone.utc)
    vips = await session.scalar(
        select(func.count(User.id)).where(or_(User.is_lifetime.is_(True), User.vip_until > now))
    ) or 0
    await message.answer(
        f"👤 <b>Foydalanuvchilar</b>\n\n👥 Jami: <b>{total}</b>\n💎 VIP: <b>{vips}</b>", reply_markup=section_kb()
    )


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "uscancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- topish va karta

@router.message(text_is("us_find"))
async def find_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(FindUser.ref)
    await message.answer(
        "🔎 Foydalanuvchi <b>ID</b> si, <b>@username</b> yoki undan <b>forward</b> qilingan xabarni yuboring.\n\n"
        f"👇 Yoki pastdagi <b>{PICK_TEXT}</b> tugmasini bosing:",
        reply_markup=cancel_kb(),
    )


@router.message(F.users_shared.request_id == PICK_USER)
@router.message(FindUser.ref)
async def find_user(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text and message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    user = await resolve_user(session, message)
    if user is None:
        return await message.answer(not_found_text(message), reply_markup=cancel_kb())
    await state.clear()
    await show_card(message, session, user.id, message.from_user.id, edit=False)


async def build_card(session: AsyncSession, user_id: int, admin_id: int) -> tuple[str, Markup] | None:
    u = await session.get(User, user_id)
    if u is None:
        return None
    paid, spent = (
        await session.execute(
            select(func.count(Payment.id), func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.user_id == u.id, Payment.status == "approved"
            )
        )
    ).one()
    refs = await session.scalar(select(func.count(Referral.id)).where(Referral.referrer_id == u.id)) or 0
    views = await session.scalar(select(func.count(ViewLog.id)).where(ViewLog.user_id == u.id)) or 0
    ban = await get_active_ban(session, u.id)
    admin_flag = await is_admin(session, u.id)

    if u.is_lifetime:
        vip = "👑 umrbod"
    elif u.is_vip:
        vip = f"🟢 {fmt_dt(u.vip_until)} gacha"
    else:
        vip = "❌ yo'q"
    ban_line = "✅ yo'q"
    if ban:
        ban_line = f"🚫 {fmt_dt(ban.expires_at) + ' gacha' if ban.expires_at else 'doimiy'} — {esc(ban.reason) or 'sababsiz'}"
    text = (
        f"👤 <b>{esc(u.full_name) or '—'}</b>{' • 👮 admin' if admin_flag else ''}\n"
        f"🆔 <code>{u.id}</code> • {'@' + u.username if u.username else 'username yo`q'}\n"
        f"🌐 Til: {u.lang or 'tanlanmagan'} • 📅 Qo'shilgan: {fmt_dt(u.created_at, with_time=False)}\n"
        f"🕒 Oxirgi faollik: {fmt_dt(u.last_active)}\n"
        f"💎 VIP: {vip}\n"
        f"🚫 Ban: {ban_line}\n"
        f"🤖 Botni bloklagan: {'ha' if u.is_blocked else 'yo`q'}\n"
        f"💳 To'lovlar: {paid} ta • {money(int(spent))} so'm\n"
        f"👥 Takliflari: {refs} • 👀 Ko'rganlari: {views}"
        + (f"\n🔗 Taklif qilgan: <code>{u.referrer_id}</code>" if u.referrer_id else "")
        + (f"\n📍 Manba: {u.source}" if u.source else "")
    )
    rows = [
        [Btn(text="💎 VIP berish", callback_data=f"uv:{u.id}"), Btn(text="🗑 VIP olish", callback_data=f"uvr:{u.id}")],
        [Btn(text="✉️ Xabar yuborish", callback_data=f"um:{u.id}"), Btn(text="📜 Tarix", callback_data=f"uh:{u.id}")],
    ]
    if await has_permission(session, admin_id, "ban") and not admin_flag:
        rows.append(
            [Btn(text="✅ Unban", callback_data=f"ubn:{u.id}")] if ban else [Btn(text="🚫 Ban", callback_data=f"bn:{u.id}")]
        )
    return text, Markup(inline_keyboard=rows)


async def show_card(target: Message, session: AsyncSession, user_id: int, admin_id: int, edit: bool = True) -> None:
    built = await build_card(session, user_id, admin_id)
    if built is None:
        return await target.answer("😕 Foydalanuvchi topilmadi.")
    text, kb = built
    if edit:
        await target.edit_text(text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(F.data.regexp(r"^uc:\d+$"))
async def open_card(call: CallbackQuery, session: AsyncSession) -> None:
    await show_card(call.message, session, int(call.data.split(":")[1]), call.from_user.id)
    await call.answer()


# ---------------------------------------------------------------- VIP berish / olish

@router.callback_query(F.data.regexp(r"^uv:\d+$"))
async def vip_menu(call: CallbackQuery) -> None:
    uid = call.data.split(":")[1]
    rows = [
        [Btn(text=f"{d} kun", callback_data=f"uvd:{uid}:{d}") for d in (1, 7, 30)],
        [Btn(text="365 kun", callback_data=f"uvd:{uid}:365"), Btn(text="👑 Umrbod", callback_data=f"uvd:{uid}:life")],
        [Btn(text="🔙 Orqaga", callback_data=f"uc:{uid}")],
    ]
    await call.message.edit_text("💎 Qancha muddatga VIP beramiz? (faol VIP ustiga qo'shiladi)", reply_markup=Markup(inline_keyboard=rows))
    await call.answer()


@router.callback_query(F.data.startswith("uvd:"))
async def vip_give(call: CallbackQuery, session: AsyncSession) -> None:
    _, uid, d = call.data.split(":")
    user = await session.get(User, int(uid))
    if not user:
        return await call.answer("Topilmadi", show_alert=True)
    if d == "life":
        user.is_lifetime = True
        until = None
    else:
        until = grant_days(user, int(d))
    await log_action(session, call.from_user.id, "user.vip_give", "user", user.id, {"days": d})
    await session.flush()
    lang = user.lang or "uz"
    try:
        text = t(lang, "vip_gift", until=fmt_dt(until) if until else t(lang, "until_lifetime"))
        await call.bot.send_message(user.id, text)
    except TelegramAPIError:
        pass  # foydalanuvchi botni bloklagan bo'lishi mumkin
    await call.answer("✅ VIP berildi")
    await show_card(call.message, session, user.id, call.from_user.id)


@router.callback_query(F.data.startswith("uvr:"))
async def vip_remove(call: CallbackQuery, session: AsyncSession) -> None:
    user = await session.get(User, int(call.data.split(":")[1]))
    if not user:
        return await call.answer("Topilmadi", show_alert=True)
    user.vip_until, user.is_lifetime = None, False
    await log_action(session, call.from_user.id, "user.vip_remove", "user", user.id)
    await session.flush()
    await call.answer("🗑 VIP olib tashlandi")
    await show_card(call.message, session, user.id, call.from_user.id)


# ---------------------------------------------------------------- xabar yuborish

@router.callback_query(F.data.startswith("um:"))
async def message_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(UserMessage.content)
    await state.update_data(target=int(call.data.split(":")[1]))
    await call.message.answer("✉️ Yuboriladigan xabarni yozing (matn, rasm, video — istalgan):", reply_markup=cancel_kb())
    await call.answer()


@router.message(UserMessage.content)
async def message_send(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text and (message.text.strip() in MENU_TEXTS or message.text.startswith("/")):
        await state.clear()
        return await message.answer("🚫 Bekor qilindi.", reply_markup=section_kb())
    data = await state.get_data()
    await state.clear()
    try:
        await message.bot.copy_message(data["target"], message.chat.id, message.message_id)
    except TelegramAPIError as e:
        return await message.answer(f"❌ Yuborib bo'lmadi: {e}", reply_markup=section_kb())
    await log_action(session, message.from_user.id, "user.message", "user", data["target"])
    await message.answer("✅ Xabar yuborildi.", reply_markup=section_kb())


# ---------------------------------------------------------------- tarix

@router.callback_query(F.data.startswith("uh:"))
async def history(call: CallbackQuery, session: AsyncSession) -> None:
    uid = int(call.data.split(":")[1])
    pays = (
        await session.execute(
            select(Payment, Plan.name_uz).join(Plan, Plan.id == Payment.plan_id).where(Payment.user_id == uid)
            .order_by(Payment.id.desc()).limit(10)
        )
    ).all()
    views = (
        await session.execute(
            select(Movie.code, Movie.title_uz, ViewLog.created_at).join(Movie, Movie.id == ViewLog.movie_id)
            .where(ViewLog.user_id == uid).order_by(ViewLog.id.desc()).limit(10)
        )
    ).all()
    lines = [f"📜 <b>Tarix</b> (<code>{uid}</code>)\n", "💳 <b>To'lovlar:</b>"]
    lines += [f"{STATUS.get(p.status, '•')} #{p.id} {esc(name)} — {money(p.amount)} so'm" for p, name in pays] or ["—"]
    lines += ["", "👀 <b>Oxirgi ko'rganlari:</b>"]
    lines += [f"🎬 {code} • {esc(title) or '—'} • {fmt_dt(at)}" for code, title, at in views] or ["—"]
    await call.answer()
    await call.message.answer("\n".join(lines))


# ---------------------------------------------------------------- VIP ro'yxati

@router.message(text_is("us_vip"))
async def vip_list(message: Message, session: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    rows = (
        await session.scalars(
            select(User).where(or_(User.is_lifetime.is_(True), User.vip_until > now))
            .order_by(User.is_lifetime.desc(), User.vip_until.desc()).limit(30)
        )
    ).all()
    if not rows:
        return await message.answer("📭 Hozircha VIP foydalanuvchilar yo'q.")
    lines = ["🏅 <b>VIP foydalanuvchilar</b> (oxirgi 30 ta):\n"]
    for u in rows:
        name = f"@{u.username}" if u.username else (esc(u.full_name) or "—")
        until = "👑 umrbod" if u.is_lifetime else f"🟢 {fmt_dt(u.vip_until, with_time=False)} gacha"
        lines.append(f"{name} (<code>{u.id}</code>) — {until}")
    await message.answer("\n".join(lines))
