"""Admin: referal dasturi sozlamalari va statistika (matnlar faqat o'zbekcha)."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Referral, User
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services import referrals
from app.services.audit import log_action
from app.services.settings_store import set_setting
from app.states.promo import SetRefBonus
from app.utils.text import esc

router = Router(name="admin_referral")
router.message.filter(HasPerm("referral"))
router.callback_query.filter(HasPerm("referral"))


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "rf_set")), KeyboardButton(text=t("uz", "rf_top"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="rfcancel")]])


async def overview(session: AsyncSession) -> str:
    days = await referrals.bonus_days(session)
    total = await session.scalar(select(func.count(Referral.id))) or 0
    rewarded = await session.scalar(select(func.count(Referral.id)).where(Referral.rewarded.is_(True))) or 0
    given = await session.scalar(select(func.coalesce(func.sum(Referral.bonus_days), 0))) or 0
    state = f"✅ yoqilgan ({days} kun / taklif)" if days > 0 else "⏸ o'chirilgan"
    return (
        "🤝 <b>Referal dasturi</b>\n\n"
        f"📶 Holat: {state}\n"
        f"👥 Jami takliflar: <b>{total}</b>\n"
        f"🎁 Bonus berilgan: <b>{rewarded}</b> ta • jami <b>{given}</b> kun VIP"
    )


@router.message(text_is("adm_referral"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer(await overview(session), reply_markup=section_kb())


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "rfcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


@router.message(text_is("rf_set"))
async def set_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SetRefBonus.days)
    await message.answer(
        "🎁 Har bir haqiqiy taklif uchun necha kun VIP berilsin?\n"
        "Raqam yuboring (<code>0</code> — referal dasturini o'chirish):",
        reply_markup=cancel_kb(),
    )


@router.message(SetRefBonus.days, F.text)
async def set_days(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    if not text.isdigit() or int(text) > 365:
        return await message.answer("⚠️ 0 dan 365 gacha raqam yuboring.", reply_markup=cancel_kb())
    await set_setting(session, "ref_bonus_days", text)
    await log_action(session, message.from_user.id, "referral.bonus", "setting", "ref_bonus_days", {"days": int(text)})
    await state.clear()
    await message.answer("✅ Saqlandi.\n\n" + await overview(session), reply_markup=section_kb())


@router.message(text_is("rf_top"))
async def top(message: Message, session: AsyncSession) -> None:
    rows = (
        await session.execute(
            select(Referral.referrer_id, func.count(Referral.id), func.coalesce(func.sum(Referral.bonus_days), 0))
            .group_by(Referral.referrer_id)
            .order_by(func.count(Referral.id).desc())
            .limit(10)
        )
    ).all()
    if not rows:
        return await message.answer("📭 Hali takliflar yo'q.")
    names = {u.id: u for u in (await session.scalars(select(User).where(User.id.in_([r[0] for r in rows])))).all()}
    lines = ["🏆 <b>Eng ko'p taklif qilganlar:</b>\n"]
    for i, (uid, count, bonus) in enumerate(rows, 1):
        u = names.get(uid)
        label = f"@{u.username}" if u and u.username else (esc(u.full_name) if u else str(uid))
        lines.append(f"{i}. {label} (<code>{uid}</code>) — {count} ta • {bonus} kun")
    await message.answer("\n".join(lines))
