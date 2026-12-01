"""Admin: promo-kodlar (foizli, summali, bepul kunli) — matnlar faqat o'zbekcha."""
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment, Plan, PromoCode
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services import promos
from app.services.audit import log_action
from app.services.vip import active_plans, money
from app.states.promo import AddPromo
from app.utils.timefmt import fmt_dt

router = Router(name="admin_promo")
router.message.filter(HasPerm("promo"))
router.callback_query.filter(HasPerm("promo"))


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "pr_add")), KeyboardButton(text=t("uz", "pr_list"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="prcancel")]])


def value_text(p: PromoCode) -> str:
    if p.kind == "percent":
        return f"−{p.value}%"
    if p.kind == "amount":
        return f"−{money(p.value)} so'm"
    return f"+{p.value} kun VIP"


def limits_text(p: PromoCode) -> str:
    uses = f"{p.used_count}/{p.max_uses}" if p.max_uses else f"{p.used_count}/∞"
    until = fmt_dt(p.expires_at, with_time=False) if p.expires_at else "muddatsiz"
    return f"{uses} • {until}"


@router.message(text_is("adm_promo"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("🎟 <b>Promo-kodlar</b>", reply_markup=section_kb())
    await show_list(message, session)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "prcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- ro'yxat va karta

@router.message(text_is("pr_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    rows = list((await session.scalars(select(PromoCode).order_by(PromoCode.id.desc()).limit(40))).all())
    if not rows:
        text, markup = "📭 Promo-kodlar yo'q. <b>➕ Promo-kod qo'shish</b> tugmasini bosing.", None
    else:
        text = "📋 <b>Promo-kodlar:</b>\n\n" + "\n".join(
            f"{'✅' if p.is_active else '⏸'} <code>{p.code}</code> — {value_text(p)} • {limits_text(p)}" for p in rows
        )
        markup = Markup(inline_keyboard=[[Btn(text=f"🎟 {p.code}", callback_data=f"pm:{p.id}")] for p in rows])
    if edit:
        await target.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


async def show_promo(target: Message, session: AsyncSession, promo_id: int) -> None:
    p = await session.get(PromoCode, promo_id)
    if not p:
        return await target.edit_text("😕 Topilmadi.")
    if p.plan_ids:
        names = [pl.name_uz for pl in (await session.scalars(select(Plan).where(Plan.id.in_(p.plan_ids)))).all()]
        plans = ", ".join(names) or "—"
    else:
        plans = "barcha tariflar"
    text = (
        f"🎟 <b><code>{p.code}</code></b>\n"
        f"🏷 {promos.KIND_LABEL[p.kind]}: <b>{value_text(p)}</b>\n"
        f"📊 Ishlatilgan: {limits_text(p)}\n"
        f"👤 Har foydalanuvchiga: {'1 marta' if p.per_user_once else 'cheksiz'}\n"
        f"📦 Tariflar: {plans}\n"
        f"📶 Holat: {'✅ faol' if p.is_active else '⏸ to`xtatilgan'}"
    )
    kb = Markup(
        inline_keyboard=[
            [Btn(text="⏸ To'xtatish" if p.is_active else "▶️ Yoqish", callback_data=f"pmx:{p.id}")],
            [Btn(text="🗑 O'chirish", callback_data=f"pmd:{p.id}"), Btn(text="🔙 Orqaga", callback_data="pmlist")],
        ]
    )
    await target.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "pmlist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, edit=True)
    await call.answer()


@router.callback_query(F.data.regexp(r"^pm:\d+$"))
async def open_promo(call: CallbackQuery, session: AsyncSession) -> None:
    await show_promo(call.message, session, int(call.data.split(":")[1]))
    await call.answer()


@router.callback_query(F.data.startswith("pmx:"))
async def toggle(call: CallbackQuery, session: AsyncSession) -> None:
    p = await session.get(PromoCode, int(call.data.split(":")[1]))
    if not p:
        return await call.answer("Topilmadi", show_alert=True)
    p.is_active = not p.is_active
    await log_action(session, call.from_user.id, "promo.toggle", "promo", p.id, {"active": p.is_active})
    await session.flush()
    await show_promo(call.message, session, p.id)
    await call.answer()


@router.callback_query(F.data.startswith("pmd:"))
async def delete_promo(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    p = await session.get(PromoCode, int(parts[1]))
    if not p:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha", callback_data=f"pmd:{p.id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"pm:{p.id}")]])
        await call.message.edit_text(f"⚠️ <code>{p.code}</code> o'chirilsinmi?", reply_markup=kb)
        return await call.answer()
    in_payments = await session.scalar(select(func.count(Payment.id)).where(Payment.promo_id == p.id))
    if in_payments:  # to'lovlar tarixi buzilmasligi uchun faqat to'xtatamiz
        p.is_active = False
        await log_action(session, call.from_user.id, "promo.hide", "promo", p.id)
        await session.flush()
        await call.answer("ℹ️ To'lovlarda ishlatilgan — o'chirilmadi, faqat to'xtatildi", show_alert=True)
        return await show_promo(call.message, session, p.id)
    await session.execute(delete(PromoCode).where(PromoCode.id == p.id))
    await log_action(session, call.from_user.id, "promo.delete", "promo", p.id, {"code": p.code})
    await call.answer("🗑 O'chirildi")
    await show_list(call.message, session, edit=True)


# ---------------------------------------------------------------- qo'shish

@router.message(text_is("pr_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddPromo.code)
    await state.update_data(once=True, plan_ids=[])
    await message.answer(
        "🎟 Promo-kod matnini yuboring (lotin harf, raqam, <code>_</code> yoki <code>-</code>, 3–32 belgi).\n"
        "Avtomatik yaratish uchun <code>-</code> yuboring:",
        reply_markup=cancel_kb(),
    )


@router.message(AddPromo.code, F.text)
async def add_code(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    code = promos.generate_code() if text == "-" else promos.normalize(text)
    if not promos.CODE_RE.match(code):
        return await message.answer("⚠️ Kod noto'g'ri. Faqat lotin harf, raqam, _ va - (3–32 belgi).", reply_markup=cancel_kb())
    if await session.scalar(select(PromoCode.id).where(PromoCode.code == code)):
        return await message.answer("⚠️ Bunday promo-kod allaqachon bor. Boshqasini yuboring.", reply_markup=cancel_kb())
    await state.update_data(code=code)
    await state.set_state(AddPromo.kind)
    kb = Markup(
        inline_keyboard=[
            [Btn(text="📉 Foizli chegirma", callback_data="pk:percent")],
            [Btn(text="💵 Summali chegirma", callback_data="pk:amount")],
            [Btn(text="🎁 Bepul VIP kunlar", callback_data="pk:free_days")],
            [Btn(text="🚫 Bekor qilish", callback_data="prcancel")],
        ]
    )
    await message.answer(f"✅ Kod: <code>{code}</code>\n\nTurini tanlang:", reply_markup=kb)


VALUE_PROMPT = {
    "percent": "📉 Necha foiz chegirma? (1–90 oralig'ida raqam):",
    "amount": f"💵 Necha so'm chegirma? (kamida 1000):",
    "free_days": "🎁 Necha kun bepul VIP? (1–365):",
}


@router.callback_query(AddPromo.kind, F.data.startswith("pk:"))
async def add_kind(call: CallbackQuery, state: FSMContext) -> None:
    kind = call.data.split(":")[1]
    await state.update_data(kind=kind)
    await state.set_state(AddPromo.value)
    await call.message.edit_text(VALUE_PROMPT[kind], reply_markup=cancel_kb())
    await call.answer()


@router.message(AddPromo.value, F.text)
async def add_value(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    text = message.text.strip().replace(" ", "")
    ranges = {"percent": (1, 90), "amount": (1000, 100_000_000), "free_days": (1, 365)}
    lo, hi = ranges[data["kind"]]
    if not text.isdigit() or not lo <= int(text) <= hi:
        return await message.answer(f"⚠️ {lo} dan {hi} gacha raqam yuboring.", reply_markup=cancel_kb())
    await state.update_data(value=int(text))
    await state.set_state(AddPromo.max_uses)
    await message.answer("👥 Jami necha marta ishlatilishi mumkin? (raqam yoki <code>-</code> — cheksiz):", reply_markup=cancel_kb())


@router.message(AddPromo.max_uses, F.text)
async def add_max_uses(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text != "-" and (not text.isdigit() or int(text) < 1):
        return await message.answer("⚠️ 1 yoki undan katta raqam yoki - yuboring.", reply_markup=cancel_kb())
    await state.update_data(max_uses=None if text == "-" else int(text))
    await state.set_state(AddPromo.expires)
    await message.answer("⏳ Necha kun amal qiladi? (raqam yoki <code>-</code> — muddatsiz):", reply_markup=cancel_kb())


async def plans_step(target: Message, state: FSMContext, session: AsyncSession, edit: bool = False) -> None:
    data = await state.get_data()
    chosen = set(data.get("plan_ids", []))
    rows = [
        [Btn(text=f"{'✅' if p.id in chosen else '⬜'} {p.emoji} {p.name_uz}", callback_data=f"ppl:{p.id}")]
        for p in await active_plans(session)
    ]
    rows.append([Btn(text="♻️ Hammasi", callback_data="ppall"), Btn(text="➡️ Davom", callback_data="ppdone")])
    rows.append([Btn(text="🚫 Bekor qilish", callback_data="prcancel")])
    text = "📦 Qaysi tariflarga qo'llansin? Tanlang (hech narsa tanlanmasa — hammasiga):"
    if edit:
        await target.edit_text(text, reply_markup=Markup(inline_keyboard=rows))
    else:
        await target.answer(text, reply_markup=Markup(inline_keyboard=rows))


@router.message(AddPromo.expires, F.text)
async def add_expires(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text != "-" and (not text.isdigit() or not 1 <= int(text) <= 3650):
        return await message.answer("⚠️ 1–3650 oralig'ida raqam yoki - yuboring.", reply_markup=cancel_kb())
    await state.update_data(expires_days=None if text == "-" else int(text))
    data = await state.get_data()
    if data["kind"] == "free_days":
        return await confirm_step(message, state)
    await state.set_state(AddPromo.plans)
    await plans_step(message, state, session)


@router.callback_query(AddPromo.plans, F.data.startswith("ppl:"))
async def toggle_plan(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    plan_id = int(call.data.split(":")[1])
    data = await state.get_data()
    chosen = set(data.get("plan_ids", []))
    chosen ^= {plan_id}
    await state.update_data(plan_ids=sorted(chosen))
    await plans_step(call.message, state, session, edit=True)
    await call.answer()


@router.callback_query(AddPromo.plans, F.data == "ppall")
async def all_plans(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.update_data(plan_ids=[])
    await plans_step(call.message, state, session, edit=True)
    await call.answer("Hammasi")


@router.callback_query(AddPromo.plans, F.data == "ppdone")
async def plans_done(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await call.message.edit_reply_markup(reply_markup=None)
    await confirm_step(call.message, state)


def confirm_kb(once: bool) -> Markup:
    return Markup(
        inline_keyboard=[
            [Btn(text=f"👤 Har foydalanuvchiga 1 marta: {'✅ Ha' if once else '❌ Yo`q'}", callback_data="ponce")],
            [Btn(text="✅ Saqlash", callback_data="psave"), Btn(text="🚫 Bekor qilish", callback_data="prcancel")],
        ]
    )


def summary(data: dict) -> str:
    probe = PromoCode(code=data["code"], kind=data["kind"], value=data["value"], used_count=0, max_uses=data.get("max_uses"))
    days = data.get("expires_days")
    plans = f"{len(data['plan_ids'])} ta tarif" if data.get("plan_ids") else "barcha tariflar"
    return (
        "👀 <b>Tekshiring:</b>\n\n"
        f"🎟 <code>{data['code']}</code>\n🏷 {promos.KIND_LABEL[data['kind']]}: <b>{value_text(probe)}</b>\n"
        f"👥 Limit: {data.get('max_uses') or 'cheksiz'}\n⏳ Muddat: {f'{days} kun' if days else 'muddatsiz'}\n"
        f"📦 Tariflar: {plans if data['kind'] != 'free_days' else '—'}"
    )


async def confirm_step(target: Message, state: FSMContext) -> None:
    await state.set_state(AddPromo.confirm)
    data = await state.get_data()
    await target.answer(summary(data), reply_markup=confirm_kb(bool(data.get("once", True))))


@router.callback_query(AddPromo.confirm, F.data == "ponce")
async def toggle_once(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    once = not data.get("once", True)
    await state.update_data(once=once)
    await call.message.edit_reply_markup(reply_markup=confirm_kb(once))
    await call.answer()


@router.callback_query(AddPromo.confirm, F.data == "psave")
async def save(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    if await session.scalar(select(PromoCode.id).where(PromoCode.code == data["code"])):
        await call.answer("Bu kod allaqachon bor", show_alert=True)
        return
    days = data.get("expires_days")
    promo = PromoCode(
        code=data["code"], kind=data["kind"], value=data["value"], max_uses=data.get("max_uses"),
        expires_at=datetime.now(timezone.utc) + timedelta(days=days) if days else None,
        per_user_once=bool(data.get("once", True)),
        plan_ids=data.get("plan_ids") or None if data["kind"] != "free_days" else None,
    )
    session.add(promo)
    await session.flush()
    await log_action(session, call.from_user.id, "promo.create", "promo", promo.id, {"code": promo.code})
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Promo-kod saqlandi: <code>{promo.code}</code> ({value_text(promo)})", reply_markup=section_kb())
    await call.answer()
