"""Admin: ommaviy xabar yuborish (matnlar faqat o'zbekcha)."""
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Broadcast
from app.filters import HasPerm, text_is
from app.handlers.admin.ads import direct_markup, parse_buttons
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services import broadcast as bc
from app.services.audit import log_action
from app.states.admin import BroadcastFlow
from app.utils.timefmt import fmt_dt

router = Router(name="admin_broadcast")
router.message.filter(HasPerm("broadcast"))
router.callback_query.filter(HasPerm("broadcast"))

STATUS = {"pending": "🕓", "running": "⏳", "done": "✅", "cancelled": "🛑"}


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "bc_new")), KeyboardButton(text=t("uz", "bc_history"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="bccancel")]])


@router.message(text_is("adm_broadcast"))
async def open_section(message: Message, state: FSMContext) -> None:
    await state.clear()
    running = f"\n\n⏳ Hozir yuborilmoqda: #{', #'.join(map(str, bc.RUNNING))}" if bc.RUNNING else ""
    await message.answer(f"📨 <b>Ommaviy xabar</b>{running}", reply_markup=section_kb())


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "bccancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- tarix

@router.message(text_is("bc_history"))
async def history(message: Message, session: AsyncSession) -> None:
    rows = list((await session.scalars(select(Broadcast).order_by(Broadcast.id.desc()).limit(10))).all())
    if not rows:
        return await message.answer("📭 Hali xabar yuborilmagan.")
    lines = ["📜 <b>Oxirgi xabarlar:</b>\n"]
    for b in rows:
        lines.append(
            f"{STATUS.get(b.status, '•')} #{b.id} • {bc.SEGMENTS.get(b.segment, b.segment)} • "
            f"{b.sent}/{b.total} (❌ {b.failed}) • {fmt_dt(b.created_at)}"
        )
    await message.answer("\n".join(lines))


# ---------------------------------------------------------------- yangi xabar

@router.message(text_is("bc_new"))
async def new_start(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    if bc.RUNNING:
        return await message.answer("⏳ Hozir boshqa xabar yuborilmoqda. Tugashini kuting yoki uni to'xtating.")
    rows = []
    for key, label in bc.SEGMENTS.items():
        rows.append([Btn(text=f"{label} ({await bc.count_segment(session, key)})", callback_data=f"bcs:{key}")])
    rows.append([Btn(text="🚫 Bekor qilish", callback_data="bccancel")])
    await message.answer(
        "🎯 <b>Kimga yuboramiz?</b>\n(botni bloklaganlar va banlanganlar hisobga olinmaydi)", reply_markup=Markup(inline_keyboard=rows)
    )


@router.callback_query(F.data.startswith("bcs:"))
async def pick_segment(call: CallbackQuery, state: FSMContext) -> None:
    segment = call.data.split(":")[1]
    await state.set_state(BroadcastFlow.content)
    await state.update_data(segment=segment)
    await call.message.edit_text(
        f"🎯 {bc.SEGMENTS[segment]}\n\n📨 Yuboriladigan xabarni yozing — matn, rasm, video yoki GIF (qanday bo'lsa, shunday boradi):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(BroadcastFlow.content)
async def get_content(message: Message, state: FSMContext) -> None:
    if message.text and (message.text.strip() in MENU_TEXTS or message.text.startswith("/")):
        await state.clear()
        return await message.answer("🚫 Bekor qilindi.", reply_markup=section_kb())
    await state.update_data(content=[message.chat.id, message.message_id])
    await state.set_state(BroadcastFlow.buttons)
    await message.answer(
        "🔘 Tugmalar kerakmi? Har qatorda bittadan:\n<code>Matn | https://havola</code>\nKerak bo'lmasa <code>-</code> yuboring (ko'pi bilan 5 ta).",
        reply_markup=cancel_kb(),
    )


@router.message(BroadcastFlow.buttons, F.text)
async def get_buttons(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi.", reply_markup=section_kb())
    buttons: list[dict] = []
    if text != "-":
        parsed = parse_buttons(text)
        if isinstance(parsed, str):
            return await message.answer(f"⚠️ {parsed}", reply_markup=cancel_kb())
        buttons = parsed
    await state.update_data(buttons=buttons)
    await state.set_state(BroadcastFlow.confirm)
    data = await state.get_data()
    count = await bc.count_segment(session, data["segment"])
    try:
        await message.bot.copy_message(
            message.chat.id, data["content"][0], data["content"][1], reply_markup=direct_markup(buttons)
        )
    except TelegramAPIError as e:
        await state.clear()
        return await message.answer(f"❌ Xabarni ko'rsatib bo'lmadi: {e}", reply_markup=section_kb())
    kb = Markup(
        inline_keyboard=[
            [Btn(text=f"✅ Yuborish ({count} kishiga)", callback_data="bcgo")],
            [Btn(text="🚫 Bekor qilish", callback_data="bccancel")],
        ]
    )
    await message.answer(f"👆 Xabar shunday ko'rinadi.\n\n🎯 {bc.SEGMENTS[data['segment']]}: <b>{count}</b> kishi. Yuboraylikmi?", reply_markup=kb)


@router.callback_query(BroadcastFlow.confirm, F.data == "bcgo")
async def go(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    if bc.RUNNING:
        return await call.answer("Boshqa xabar yuborilmoqda", show_alert=True)
    data = await state.get_data()
    await state.clear()
    row = Broadcast(
        created_by=call.from_user.id, segment=data["segment"], source_chat_id=data["content"][0],
        source_message_id=data["content"][1], status="pending",
    )
    session.add(row)
    await session.flush()
    await log_action(session, call.from_user.id, "broadcast.start", "broadcast", row.id, {"segment": row.segment})
    await call.message.edit_reply_markup(reply_markup=None)
    progress = await call.message.answer(f"📨 Xabar #{row.id} yuborish boshlanmoqda…", reply_markup=bc.stop_kb(row.id))
    await session.commit()  # ish boshlanishidan oldin yozuv bazada bo'lishi shart
    bc.start(call.bot, row.id, data.get("buttons") or None, call.message.chat.id, progress.message_id)
    await call.answer("🚀 Boshlandi")


@router.callback_query(F.data.startswith("bcstop:"))
async def stop(call: CallbackQuery, session: AsyncSession) -> None:
    bc_id = int(call.data.split(":")[1])
    res = await session.execute(
        update(Broadcast).where(Broadcast.id == bc_id, Broadcast.status.in_(("running", "pending"))).values(status="cancelled").returning(Broadcast.id)
    )
    if res.first() is None:
        return await call.answer("Bu xabar allaqachon tugagan", show_alert=True)
    await log_action(session, call.from_user.id, "broadcast.stop", "broadcast", bc_id)
    await call.answer("🛑 To'xtatilmoqda…")
