"""Admin: storage kanallar (videolar saqlanadigan yopiq kanallar) — matnlar faqat o'zbekcha."""
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, Message
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import StorageChannel, VideoFile
from app.filters import HasPerm, text_is
from app.handlers.admin.channels import _parse_ref
from app.handlers.admin.movies import MENU_TEXTS, section_kb
from app.locales import t
from app.services import storage
from app.services.audit import log_action
from app.states.channels import AddStorage
from app.utils.text import esc

router = Router(name="admin_storage")
router.message.filter(HasPerm("movies"))
router.callback_query.filter(HasPerm("movies"))


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="sccancel")]])


async def check_channel(bot: Bot, chat_id: int) -> tuple[bool, str]:
    """Bot kanalda admin va xabar yubora oladimi."""
    me = await bot.me()
    try:
        member = await bot.get_chat_member(chat_id, me.id)
    except TelegramAPIError as e:
        return False, f"Kanalga kirib bo'lmadi: {e}"
    if member.status not in ("administrator", "creator"):
        return False, "bot kanalda admin emas"
    if member.status == "administrator" and getattr(member, "can_post_messages", True) is False:
        return False, "botda xabar yuborish huquqi yo'q"
    return True, "ishlayapti"


# ---------------------------------------------------------------- ro'yxat

async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    channels = await storage.list_channels(session)
    if not channels:
        text = (
            "🗄 <b>Storage kanallar</b>\n\n📭 Hali kanal yo'q.\n\n"
            "Kanal oching (yopiq bo'lsin), botni <b>admin</b> qiling va <b>➕ Kanal qo'shish</b> tugmasini bosing."
        )
        rows = []
    else:
        lines = ["🗄 <b>Storage kanallar</b>\n"]
        rows = []
        for c in channels:
            mark = "⭐" if c.is_default and c.is_active else ("✅" if c.is_active else "⏸")
            lines.append(f"{mark} {esc(c.title)}")
            rows.append([Btn(text=f"{mark} {c.title}", callback_data=f"sc:{c.id}")])
        lines.append("\n⭐ — asosiy: yangi videolar shu kanalga tushadi. Asosiy ishlamasa, bot boshqa faol kanalga o'tadi.")
        text = "\n".join(lines)
    rows.append([Btn(text="➕ Kanal qo'shish", callback_data="scadd")])
    markup = Markup(inline_keyboard=rows)
    if edit:
        await target.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


@router.message(text_is("am_storage"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


@router.callback_query(F.data == "sclist")
async def back_to_list(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(call.message, session, edit=True)
    await call.answer()


async def show_card(target: Message, session: AsyncSession, channel_id: int) -> None:
    ch = await session.get(StorageChannel, channel_id)
    if not ch:
        return await target.edit_text("😕 Topilmadi.")
    videos = await session.scalar(select(func.count(VideoFile.id)).where(VideoFile.storage_chat_id == ch.chat_id)) or 0
    status = "⭐ asosiy" if ch.is_default and ch.is_active else ("✅ faol" if ch.is_active else "⏸ to'xtatilgan")
    rows = []
    if ch.is_active and not ch.is_default:
        rows.append([Btn(text="⭐ Asosiy qilish", callback_data=f"scd:{ch.id}")])
    rows.append(
        [
            Btn(text="⏸ To'xtatish" if ch.is_active else "▶️ Yoqish", callback_data=f"scx:{ch.id}"),
            Btn(text="🧪 Tekshirish", callback_data=f"sct:{ch.id}"),
        ]
    )
    rows.append([Btn(text="🗑 O'chirish", callback_data=f"scr:{ch.id}"), Btn(text="🔙 Orqaga", callback_data="sclist")])
    await target.edit_text(
        f"🗄 <b>{esc(ch.title)}</b>\n🆔 <code>{ch.chat_id}</code>\n📶 Holat: {status}\n🎞 Bu kanaldagi videolar: <b>{videos}</b>",
        reply_markup=Markup(inline_keyboard=rows),
    )


@router.callback_query(F.data.regexp(r"^sc:\d+$"))
async def open_card(call: CallbackQuery, session: AsyncSession) -> None:
    await show_card(call.message, session, int(call.data.split(":")[1]))
    await call.answer()


@router.callback_query(F.data.startswith("scd:"))
async def make_default(call: CallbackQuery, session: AsyncSession) -> None:
    cid = int(call.data.split(":")[1])
    await storage.set_default(session, cid)
    await log_action(session, call.from_user.id, "storage.default", "storage", cid)
    await show_card(call.message, session, cid)
    await call.answer("⭐ Asosiy kanal o'zgardi")


@router.callback_query(F.data.startswith("scx:"))
async def toggle(call: CallbackQuery, session: AsyncSession) -> None:
    ch = await session.get(StorageChannel, int(call.data.split(":")[1]))
    if not ch:
        return await call.answer("Topilmadi", show_alert=True)
    ch.is_active = not ch.is_active
    if not ch.is_active:
        ch.is_default = False
    await session.flush()
    await storage.ensure_default(session)
    await log_action(session, call.from_user.id, "storage.toggle", "storage", ch.id, {"active": ch.is_active})
    await show_card(call.message, session, ch.id)
    await call.answer()


@router.callback_query(F.data.startswith("sct:"))
async def test(call: CallbackQuery, session: AsyncSession) -> None:
    ch = await session.get(StorageChannel, int(call.data.split(":")[1]))
    if not ch:
        return await call.answer("Topilmadi", show_alert=True)
    ok, info = await check_channel(call.bot, ch.chat_id)
    await call.answer(f"{'✅' if ok else '❌'} {info}", show_alert=True)


@router.callback_query(F.data.startswith("scr:"))
async def remove(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    ch = await session.get(StorageChannel, int(parts[1]))
    if not ch:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:
        videos = await session.scalar(select(func.count(VideoFile.id)).where(VideoFile.storage_chat_id == ch.chat_id)) or 0
        kb = Markup(inline_keyboard=[[Btn(text="✅ Ha, o'chirish", callback_data=f"scr:{ch.id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"sc:{ch.id}")]])
        warn = (
            f"\n\n⚠️ Bu kanalda <b>{videos}</b> ta video bor. Ular ro'yxatdan o'chirilgach ham foydalanuvchilarga "
            "yuboriladi, lekin botni kanaldan chiqarmang va kanalni o'chirmang."
        ) if videos else ""
        await call.message.edit_text(f"⚠️ <b>{esc(ch.title)}</b> ro'yxatdan o'chirilsinmi?{warn}", reply_markup=kb)
        return await call.answer()
    await session.execute(delete(StorageChannel).where(StorageChannel.id == ch.id))
    await storage.ensure_default(session)
    await log_action(session, call.from_user.id, "storage.delete", "storage", ch.id, {"chat_id": ch.chat_id})
    await call.answer("🗑 O'chirildi")
    await show_list(call.message, session, edit=True)


# ---------------------------------------------------------------- qo'shish

@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "sccancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


@router.callback_query(F.data == "scadd")
async def add_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddStorage.ref)
    await call.message.answer(
        "🗄 <b>Storage kanal qo'shish</b>\n\nQuyidagilardan birini yuboring:\n"
        "• kanaldan <b>forward</b> qilingan istalgan post\n"
        "• <code>@kanal_username</code> yoki kanal ID si (<code>-100...</code>)\n\n"
        "⚠️ Bot avval shu kanalda <b>admin</b> bo'lishi kerak (xabar yuborish huquqi bilan).",
        reply_markup=cancel_kb(),
    )
    await call.answer()


async def _register(bot: Bot, session: AsyncSession, admin_id: int, ref: int | str) -> tuple[bool, str, StorageChannel | None]:
    try:
        chat = await bot.get_chat(ref)
    except TelegramAPIError as e:
        return False, f"❌ Kanal topilmadi: {e}", None
    if chat.type not in ("channel", "supergroup"):
        return False, "⚠️ Bu kanal emas.", None
    ok, info = await check_channel(bot, chat.id)
    if not ok:
        return False, f"❌ <b>{esc(chat.title)}</b>: {esc(info)}. Botni kanalga admin qiling va qayta yuboring.", None
    channel = await storage.add_channel(session, chat.id, chat.title or str(chat.id))
    await log_action(session, admin_id, "storage.add", "storage", channel.id, {"chat_id": chat.id})
    return True, f"✅ <b>{esc(channel.title)}</b> storage kanallarga qo'shildi.", channel


@router.message(AddStorage.ref)
async def add_resolve(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if (message.text or "").strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    ref = _parse_ref(message)
    if ref is None:
        return await message.answer(
            "⚠️ Tushunmadim. Kanaldan post forward qiling, @username yoki ID yuboring.", reply_markup=cancel_kb()
        )
    ok, text, _ = await _register(message.bot, session, message.from_user.id, ref)
    if not ok:
        return await message.answer(text, reply_markup=cancel_kb())
    await state.clear()
    await message.answer(text, reply_markup=section_kb())
    await show_list(message, session)


# ---------------------------------------------------------------- bot kanalga admin bo'lganda taklifdan

@router.callback_query(F.data.regexp(r"^sca:-?\d+$"))
async def add_from_prompt(call: CallbackQuery, session: AsyncSession) -> None:
    ok, text, _ = await _register(call.bot, session, call.from_user.id, int(call.data.split(":")[1]))
    await call.answer()
    await call.message.edit_text(text)


@router.callback_query(F.data == "scn")
async def dismiss(call: CallbackQuery) -> None:
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Mayli")
