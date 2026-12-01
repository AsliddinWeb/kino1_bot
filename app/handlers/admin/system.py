"""Admin (faqat superuser): audit log, texnik rejim, CSV eksport — matnlar faqat o'zbekcha."""
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile, CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog, User
from app.filters import IsSuperuser, text_is
from app.services import exporter
from app.services.audit import log_action
from app.services.review import PAYMENT_CHAT_KEY
from app.services.settings_store import get_setting, set_setting
from app.utils.timefmt import fmt_dt
from app.utils.text import esc

router = Router(name="admin_system")
router.message.filter(IsSuperuser())
router.callback_query.filter(IsSuperuser())

PAGE = 10


# ---------------------------------------------------------------- audit log

async def audit_page(session: AsyncSession, page: int) -> tuple[str, Markup | None]:
    total = await session.scalar(select(func.count(AuditLog.id))) or 0
    if not total:
        return "📭 Audit log bo'sh.", None
    rows = (await session.scalars(select(AuditLog).order_by(AuditLog.id.desc()).offset(page * PAGE).limit(PAGE))).all()
    users = {u.id: u for u in (await session.scalars(select(User).where(User.id.in_({r.admin_id for r in rows})))).all()}
    lines = [f"🧾 <b>Audit log</b> — {total} ta yozuv (sahifa {page + 1})\n"]
    for r in rows:
        u = users.get(r.admin_id)
        who = f"@{u.username}" if u and u.username else str(r.admin_id)  # username: faqat lotin/raqam/_
        target = f" → {r.target_type}#{r.target_id}" if r.target_type else ""
        details = f"\n   <i>{esc(str(r.details)[:70])}</i>" if r.details else ""
        lines.append(f"🕒 {fmt_dt(r.created_at)} • {who}\n   <b>{r.action}</b>{target}{details}")
    nav = []
    if page > 0:
        nav.append(Btn(text="◀️", callback_data=f"au:{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(Btn(text="▶️", callback_data=f"au:{page + 1}"))
    return "\n".join(lines), Markup(inline_keyboard=[nav]) if nav else None


@router.message(text_is("adm_audit"))
async def open_audit(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    text, kb = await audit_page(session, 0)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("au:"))
async def audit_nav(call: CallbackQuery, session: AsyncSession) -> None:
    text, kb = await audit_page(session, int(call.data.split(":")[1]))
    try:
        await call.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await call.answer()


# ---------------------------------------------------------------- texnik rejim

def maint_view(on: bool) -> tuple[str, Markup]:
    text = (
        "🛠 <b>Texnik rejim</b>\n\n"
        f"Holat: {'🔴 <b>YOQILGAN</b> — foydalanuvchilarga bot vaqtincha ishlamayapti deb javob beriladi' if on else '🟢 <b>o`chiq</b> — bot odatdagidek ishlayapti'}\n\n"
        "Adminlar rejim yoqilganda ham botdan foydalana oladi."
    )
    btn = Btn(text="🟢 O'chirish" if on else "🔴 Yoqish", callback_data="mt:toggle")
    return text, Markup(inline_keyboard=[[btn]])


@router.message(text_is("adm_maint"))
async def open_maint(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    text, kb = maint_view(await get_setting(session, "maintenance") == "1")
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "mt:toggle")
async def toggle_maint(call: CallbackQuery, session: AsyncSession) -> None:
    on = await get_setting(session, "maintenance") != "1"
    await set_setting(session, "maintenance", "1" if on else "0")
    await log_action(session, call.from_user.id, "maintenance", "setting", "maintenance", {"on": on})
    text, kb = maint_view(on)
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer("🔴 Yoqildi" if on else "🟢 O'chirildi")


# ---------------------------------------------------------------- eksport

@router.message(text_is("adm_export"))
async def open_export(message: Message, state: FSMContext) -> None:
    await state.clear()
    rows = [[Btn(text=label, callback_data=f"ex:{key}")] for key, label in exporter.EXPORTS.items()]
    await message.answer("📤 <b>Eksport</b> (CSV)\nQaysi ma'lumotni yuklab olamiz?", reply_markup=Markup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("ex:"))
async def export(call: CallbackQuery, session: AsyncSession) -> None:
    kind = call.data.split(":")[1]
    if kind not in exporter.EXPORTS:
        return await call.answer()
    await call.answer("⏳ Tayyorlanmoqda…")
    filename, data = await exporter.build(session, kind)
    await log_action(session, call.from_user.id, "export", "export", kind, {"bytes": len(data)})
    await call.message.answer_document(BufferedInputFile(data, filename=filename), caption=f"📤 {exporter.EXPORTS[kind]}")


# ---------------------------------------------------------------- cheklar guruhi (bot guruhga qo'shilganda taklif)

PAYMENT_GROUP_HELLO = (
    "✅ Bu guruh <b>cheklar guruhi</b> qilib belgilandi.\n"
    "To'lov cheklari shu yerga tushadi. ✅ Tasdiqlash / ❌ Rad etish tugmalarini bot adminlari bosa oladi."
)


@router.callback_query(F.data.regexp(r"^pgset:-?\d+$"))
async def set_payment_group(call: CallbackQuery, session: AsyncSession) -> None:
    chat_id = int(call.data.split(":")[1])
    try:  # bot guruhga yoza oladimi — avval tekshiramiz
        await call.bot.send_message(chat_id, PAYMENT_GROUP_HELLO)
    except TelegramAPIError as e:
        await call.answer()
        return await call.message.edit_text(
            f"❌ Guruhga xabar yuborib bo'lmadi: {esc(e.message)}\n"
            "Botga guruhda xabar yozish huquqini bering (yoki admin qiling) va qayta urinib ko'ring."
        )
    await set_setting(session, PAYMENT_CHAT_KEY, str(chat_id))
    await log_action(session, call.from_user.id, "payment_group.set", "setting", PAYMENT_CHAT_KEY, {"chat_id": chat_id})
    await call.message.edit_text("✅ Cheklar guruhi o'rnatildi. Yangi cheklar o'sha guruhga tushadi.")
    await call.answer("✅ Tayyor")


@router.callback_query(F.data == "pgno")
async def dismiss_payment_group(call: CallbackQuery) -> None:
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Mayli")
