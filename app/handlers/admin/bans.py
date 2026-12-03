"""Admin: ban (doimiy/muddatli), unban, ommaviy ban, banlar ro'yxati (matnlar faqat o'zbekcha)."""
import re
from datetime import timedelta

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.handlers.admin.users import build_card
from app.locales import t
from app.services import bans
from app.services.audit import log_action
from app.services.lookup import PICK_BAN, PICK_TEXT, not_found_text, pick_button, resolve_user
from app.services.roles import is_admin
from app.states.admin import BanFlow, MassBan
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

router = Router(name="admin_bans")
router.message.filter(HasPerm("ban"))
router.callback_query.filter(HasPerm("ban"))

DURATIONS = {
    "1h": ("1 soat", timedelta(hours=1)), "1d": ("1 kun", timedelta(days=1)), "7d": ("7 kun", timedelta(days=7)),
    "30d": ("30 kun", timedelta(days=30)), "perm": ("♾ Doimiy", None),
}
PAGE = 10


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "bn_list")), KeyboardButton(text=t("uz", "bn_add"))],
            [KeyboardButton(text=t("uz", "bn_mass")), pick_button(PICK_BAN)],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="bncancel")]])


def duration_kb(uid: int) -> Markup:
    rows = [[Btn(text=label, callback_data=f"bnd:{uid}:{code}") for code, (label, _) in list(DURATIONS.items())[:4]]]
    rows.append([Btn(text=DURATIONS["perm"][0], callback_data=f"bnd:{uid}:perm")])
    rows.append([Btn(text="🚫 Bekor qilish", callback_data="bncancel")])
    return Markup(inline_keyboard=rows)


@router.message(text_is("adm_bans"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    _, total = await bans.list_active(session, 0, 1)
    await message.answer(f"🚫 <b>Banlar</b>\n\nFaol banlar: <b>{total}</b>", reply_markup=section_kb())


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "bncancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- ro'yxat

@router.message(text_is("bn_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session, 0, edit=False)


async def show_list(target: Message, session: AsyncSession, page: int, edit: bool) -> None:
    rows, total = await bans.list_active(session, page * PAGE, PAGE)
    if not total:
        text, kb = "✅ Faol banlar yo'q.", None
    else:
        users = {u.id: u for u in (await session.scalars(select(User).where(User.id.in_([b.user_id for b in rows])))).all()}
        lines = [f"🚫 <b>Faol banlar: {total}</b> (sahifa {page + 1})\n"]
        buttons = []
        for b in rows:
            u = users.get(b.user_id)
            name = f"@{u.username}" if u and u.username else (esc(u.full_name) if u and u.full_name else "—")
            until = f"{fmt_dt(b.expires_at)} gacha" if b.expires_at else "doimiy"
            lines.append(f"• {name} (<code>{b.user_id}</code>) — {until}\n   📝 {esc(b.reason) or 'sababsiz'}")
            buttons.append([Btn(text=f"✅ Unban {b.user_id}", callback_data=f"ubl:{b.user_id}:{page}")])
        nav = []
        if page > 0:
            nav.append(Btn(text="◀️", callback_data=f"bnl:{page - 1}"))
        if (page + 1) * PAGE < total:
            nav.append(Btn(text="▶️", callback_data=f"bnl:{page + 1}"))
        if nav:
            buttons.append(nav)
        text, kb = "\n".join(lines), Markup(inline_keyboard=buttons)
    if edit:
        await target.edit_text(text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("bnl:"))
async def list_page(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, int(call.data.split(":")[1]), edit=True)
    await call.answer()


@router.callback_query(F.data.startswith("ubl:"))
async def unban_from_list(call: CallbackQuery, session: AsyncSession) -> None:
    _, uid, page = call.data.split(":")
    await bans.unban_user(session, int(uid))
    await log_action(session, call.from_user.id, "user.unban", "user", uid)
    await call.answer("✅ Unban qilindi")
    await show_list(call.message, session, int(page), edit=True)


@router.callback_query(F.data.startswith("ubn:"))
async def unban_from_card(call: CallbackQuery, session: AsyncSession) -> None:
    uid = int(call.data.split(":")[1])
    await bans.unban_user(session, uid)
    await log_action(session, call.from_user.id, "user.unban", "user", uid)
    await call.answer("✅ Unban qilindi")
    built = await build_card(session, uid, call.from_user.id)
    if built:
        await call.message.edit_text(built[0], reply_markup=built[1])


# ---------------------------------------------------------------- ban qilish

async def _guard(session: AsyncSession, uid: int) -> str | None:
    if await is_admin(session, uid):
        return "⛔ Adminni ban qilib bo'lmaydi."
    return None


@router.callback_query(F.data.regexp(r"^bn:\d+$"))
async def ban_from_card(call: CallbackQuery, session: AsyncSession) -> None:
    uid = int(call.data.split(":")[1])
    if err := await _guard(session, uid):
        return await call.answer(err, show_alert=True)
    await call.message.edit_text(f"🚫 <code>{uid}</code> ni qancha muddatga banlaymiz?", reply_markup=duration_kb(uid))
    await call.answer()


@router.message(text_is("bn_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(BanFlow.target)
    await message.answer(
        "🚫 Kimni banlaymiz? <b>ID</b>, <b>@username</b> yoki forward qilingan xabarni yuboring.\n\n"
        f"👇 Yoki pastdagi <b>{PICK_TEXT}</b> tugmasini bosing:",
        reply_markup=cancel_kb(),
    )


@router.message(F.users_shared.request_id == PICK_BAN)
@router.message(BanFlow.target)
async def add_target(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text and message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    user = await resolve_user(session, message, create_stub=True)
    if user is None:
        return await message.answer(not_found_text(message), reply_markup=cancel_kb())
    if err := await _guard(session, user.id):
        return await message.answer(err, reply_markup=cancel_kb())
    await message.answer(f"🚫 <code>{user.id}</code> ni qancha muddatga banlaymiz?", reply_markup=duration_kb(user.id))


@router.callback_query(F.data.startswith("bnd:"))
async def pick_duration(call: CallbackQuery, state: FSMContext) -> None:
    _, uid, code = call.data.split(":")
    await state.set_state(BanFlow.reason)
    await state.update_data(uid=int(uid), code=code)
    await call.message.edit_text(
        f"⏳ Muddat: <b>{DURATIONS[code][0]}</b>\n\n📝 Ban sababini yozing (yoki <code>-</code> — sababsiz):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(BanFlow.reason, F.text)
async def apply_ban(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    data = await state.get_data()
    await state.clear()
    if err := await _guard(session, data["uid"]):
        return await message.answer(err, reply_markup=section_kb())
    label, duration = DURATIONS[data["code"]]
    reason = None if text == "-" else text[:300]
    await bans.ban_user(session, data["uid"], message.from_user.id, reason, duration)
    await log_action(session, message.from_user.id, "user.ban", "user", data["uid"], {"duration": label, "reason": reason})
    await message.answer(f"🚫 <code>{data['uid']}</code> banlandi ({label}).", reply_markup=section_kb())
    built = await build_card(session, data["uid"], message.from_user.id)
    if built:
        await message.answer(built[0], reply_markup=built[1])


# ---------------------------------------------------------------- ommaviy ban

@router.message(text_is("bn_mass"))
async def mass_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(MassBan.ids)
    await message.answer(
        "🚫 <b>Ommaviy ban</b>\n\nFoydalanuvchi ID larini yuboring (bo'sh joy, vergul yoki har qatorda bittadan).\n"
        "Hammasi <b>doimiy</b> banlanadi. Adminlar o'tkazib yuboriladi.",
        reply_markup=cancel_kb(),
    )


@router.message(MassBan.ids, F.text)
async def mass_ids(message: Message, state: FSMContext) -> None:
    if message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    ids = sorted({int(x) for x in re.findall(r"\d{4,15}", message.text)})
    if not ids:
        return await message.answer("⚠️ Birorta ID topilmadi.", reply_markup=cancel_kb())
    if len(ids) > 500:
        return await message.answer("⚠️ Bir martada ko'pi bilan 500 ta ID.", reply_markup=cancel_kb())
    await state.update_data(ids=ids)
    await state.set_state(MassBan.reason)
    await message.answer(f"📋 {len(ids)} ta ID topildi.\n\n📝 Umumiy sababni yozing (yoki <code>-</code>):", reply_markup=cancel_kb())


@router.message(MassBan.reason, F.text)
async def mass_apply(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    data = await state.get_data()
    await state.clear()
    reason = None if text == "-" else text[:300]
    done = skipped = 0
    for uid in data["ids"]:
        if await is_admin(session, uid):
            skipped += 1
            continue
        if await session.get(User, uid) is None:
            session.add(User(id=uid, full_name=""))
            await session.flush()
        await bans.ban_user(session, uid, message.from_user.id, reason, None)
        done += 1
    await log_action(session, message.from_user.id, "user.mass_ban", None, None, {"count": done, "reason": reason})
    await message.answer(f"✅ Banlandi: <b>{done}</b> ta\n⛔ O'tkazib yuborildi (adminlar): <b>{skipped}</b> ta", reply_markup=section_kb())
