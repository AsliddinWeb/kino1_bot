"""Admin: adminlarni qo'shish/o'chirish va ruxsatlarini boshqarish — faqat superuser (matnlar faqat o'zbekcha)."""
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
from app.db.models import Admin, AdminPermission, User
from app.filters import IsSuperuser, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services.audit import log_action
from app.services.lookup import PICK_ADMIN, PICK_TEXT, not_found_text, pick_button, resolve_user
from app.services.roles import PERMISSIONS, get_permissions, is_superuser
from app.states.admin import AddAdmin
from app.utils.text import esc

router = Router(name="admin_admins")
router.message.filter(IsSuperuser())
router.callback_query.filter(IsSuperuser())


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "ax_add")), KeyboardButton(text=t("uz", "ax_list"))],
            [pick_button(PICK_ADMIN)],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="axcancel")]])


async def label(session: AsyncSession, admin_id: int) -> str:
    u = await session.get(User, admin_id)
    name = f"@{u.username}" if u and u.username else (esc(u.full_name) if u and u.full_name else "—")
    return f"{name} (<code>{admin_id}</code>)"


@router.message(text_is("adm_admins"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("👮 <b>Adminlar</b>", reply_markup=section_kb())
    await show_list(message, session)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "axcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- ro'yxat

@router.message(text_is("ax_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    lines = ["👑 <b>Superuserlar</b> (.env):"]
    lines += [f"• <code>{uid}</code>" for uid in sorted(settings.superusers)] or ["—"]
    admins = list((await session.scalars(select(Admin).order_by(Admin.created_at))).all())
    lines += ["", "👮 <b>Adminlar:</b>"]
    buttons = []
    for a in admins:
        n = await session.scalar(select(func.count(AdminPermission.id)).where(AdminPermission.admin_id == a.id)) or 0
        lines.append(f"• {await label(session, a.id)} — {n}/{len(PERMISSIONS)} ruxsat")
        buttons.append([Btn(text=f"👮 {a.id}", callback_data=f"axc:{a.id}")])
    if not admins:
        lines.append("—")
    text, kb = "\n".join(lines), (Markup(inline_keyboard=buttons) if buttons else None)
    if edit:
        await target.edit_text(text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(F.data == "axlist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, edit=True)
    await call.answer()


# ---------------------------------------------------------------- ruxsatlar

async def show_admin(target: Message, session: AsyncSession, admin_id: int, edit: bool = True) -> None:
    if await session.get(Admin, admin_id) is None:
        return await target.answer("😕 Admin topilmadi.")
    perms = await get_permissions(session, admin_id)
    rows = [
        [Btn(text=f"{'✅' if key in perms else '⬜'} {name}", callback_data=f"axp:{admin_id}:{key}")]
        for key, name in PERMISSIONS.items()
    ]
    rows.append([Btn(text="✅ Hammasi", callback_data=f"axpa:{admin_id}"), Btn(text="⬜ Hech biri", callback_data=f"axpn:{admin_id}")])
    rows.append([Btn(text="🗑 Adminlikdan olish", callback_data=f"axr:{admin_id}"), Btn(text="🔙 Orqaga", callback_data="axlist")])
    text = f"👮 {await label(session, admin_id)}\n\nRuxsatlarni tanlang (bosib yoqing/o'chiring):"
    kb = Markup(inline_keyboard=rows)
    if edit:
        await target.edit_text(text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(F.data.regexp(r"^axc:\d+$"))
async def open_admin(call: CallbackQuery, session: AsyncSession) -> None:
    await show_admin(call.message, session, int(call.data.split(":")[1]))
    await call.answer()


@router.callback_query(F.data.startswith("axp:"))
async def toggle_perm(call: CallbackQuery, session: AsyncSession) -> None:
    _, admin_id, perm = call.data.split(":")
    if perm not in PERMISSIONS:
        return await call.answer()
    existing = await session.scalar(
        select(AdminPermission).where(AdminPermission.admin_id == int(admin_id), AdminPermission.permission == perm)
    )
    if existing:
        await session.delete(existing)
    else:
        session.add(AdminPermission(admin_id=int(admin_id), permission=perm))
    await session.flush()
    await log_action(session, call.from_user.id, "admin.permission", "admin", admin_id, {"perm": perm, "on": existing is None})
    await show_admin(call.message, session, int(admin_id))
    await call.answer()


@router.callback_query(F.data.startswith("axpa:"))
async def perms_all(call: CallbackQuery, session: AsyncSession) -> None:
    admin_id = int(call.data.split(":")[1])
    have = set((await session.scalars(select(AdminPermission.permission).where(AdminPermission.admin_id == admin_id))).all())
    for perm in PERMISSIONS:
        if perm not in have:
            session.add(AdminPermission(admin_id=admin_id, permission=perm))
    await session.flush()
    await log_action(session, call.from_user.id, "admin.permission", "admin", admin_id, {"all": True})
    await show_admin(call.message, session, admin_id)
    await call.answer("✅ Hammasi yoqildi")


@router.callback_query(F.data.startswith("axpn:"))
async def perms_none(call: CallbackQuery, session: AsyncSession) -> None:
    admin_id = int(call.data.split(":")[1])
    await session.execute(delete(AdminPermission).where(AdminPermission.admin_id == admin_id))
    await log_action(session, call.from_user.id, "admin.permission", "admin", admin_id, {"none": True})
    await show_admin(call.message, session, admin_id)
    await call.answer("⬜ Hammasi o'chirildi")


@router.callback_query(F.data.startswith("axr:"))
async def remove_admin(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    admin_id = int(parts[1])
    if len(parts) == 2:
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha", callback_data=f"axr:{admin_id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"axc:{admin_id}")]])
        await call.message.edit_text(f"⚠️ {await label(session, admin_id)} adminlikdan olinsinmi?", reply_markup=kb)
        return await call.answer()
    await session.execute(delete(Admin).where(Admin.id == admin_id))  # ruxsatlar cascade bilan o'chadi
    await log_action(session, call.from_user.id, "admin.remove", "admin", admin_id)
    await call.answer("🗑 Adminlikdan olindi")
    await show_list(call.message, session, edit=True)
    try:
        await call.bot.send_message(admin_id, "ℹ️ Sizning adminlik huquqingiz bekor qilindi.")
    except TelegramAPIError:
        pass


# ---------------------------------------------------------------- qo'shish

@router.message(text_is("ax_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddAdmin.ref)
    await message.answer(
        "👮 Yangi adminning <b>ID</b> si, <b>@username</b> yoki undan <b>forward</b> qilingan xabarni yuboring.\n\n"
        f"👇 Yoki pastdagi <b>{PICK_TEXT}</b> tugmasini bosing:",
        reply_markup=cancel_kb(),
    )


@router.message(F.users_shared.request_id == PICK_ADMIN)
@router.message(AddAdmin.ref)
async def add_admin(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text and message.text.strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    user = await resolve_user(session, message, create_stub=True)
    if user is None:
        return await message.answer(not_found_text(message), reply_markup=cancel_kb())
    if is_superuser(user.id):
        await state.clear()
        return await message.answer("ℹ️ Bu foydalanuvchi allaqachon superuser.", reply_markup=section_kb())
    if await session.get(Admin, user.id) is not None:
        await state.clear()
        await message.answer("ℹ️ Bu foydalanuvchi allaqachon admin. Ruxsatlarini o'zgartiring:", reply_markup=section_kb())
        return await show_admin(message, session, user.id, edit=False)

    session.add(Admin(id=user.id, added_by=message.from_user.id))
    await session.flush()
    await log_action(session, message.from_user.id, "admin.add", "admin", user.id)
    await state.clear()
    await message.answer("✅ Admin qo'shildi. Endi ruxsatlarini tanlang 👇", reply_markup=section_kb())
    await show_admin(message, session, user.id, edit=False)
    try:
        await message.bot.send_message(user.id, "👮 Siz admin qilindingiz! Admin panelni ochish: /admin")
    except TelegramAPIError:
        pass
