"""Admin: majburiy kanallar (ochiq / yopiq / zayavkali) — matnlar faqat o'zbekcha."""
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, KeyboardButton, Message,
    MessageOriginChannel, ReplyKeyboardMarkup,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import JoinRequest, RequiredChannel
from app.filters import HasPerm, text_is
from app.handlers.admin.movies import MENU_TEXTS
from app.locales import t
from app.services.audit import log_action
from app.services.channels import KIND_LABEL
from app.states.channels import AddChannel
from app.utils.text import esc

router = Router(name="admin_channels")
router.message.filter(HasPerm("channels"))
router.callback_query.filter(HasPerm("channels"))


def section_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t("uz", "ac_add")), KeyboardButton(text=t("uz", "ac_list"))],
            [KeyboardButton(text=t("uz", "am_back"))],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> Markup:
    return Markup(inline_keyboard=[[Btn(text="🚫 Bekor qilish", callback_data="chcancel")]])


@router.message(text_is("adm_channels"))
async def open_section(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await message.answer("📢 <b>Majburiy kanallar</b>", reply_markup=section_kb())
    await show_list(message, session)


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t("uz", "cancelled"), reply_markup=section_kb())


@router.callback_query(F.data == "chcancel")
async def cancel_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(t("uz", "cancelled"), reply_markup=section_kb())
    await call.answer()


# ---------------------------------------------------------------- ro'yxat

@router.message(text_is("ac_list"))
async def list_cmd(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_list(message, session)


async def show_list(target: Message, session: AsyncSession, edit: bool = False) -> None:
    channels = list((await session.scalars(select(RequiredChannel).order_by(RequiredChannel.sort, RequiredChannel.id))).all())
    if not channels:
        text = "📭 Majburiy kanallar yo'q.\n\n<b>➕ Kanal qo'shish</b> tugmasi orqali qo'shing."
        markup = None
    else:
        lines = ["📋 <b>Kanallar ro'yxati:</b>\n"]
        rows = []
        for i, ch in enumerate(channels, 1):
            lines.append(f"{i}. {'✅' if ch.is_active else '⏸'} {esc(ch.title)} — {KIND_LABEL[ch.kind]}")
            rows.append([Btn(text=f"{i}. {ch.title}", callback_data=f"ch:{ch.id}")])
        text = "\n".join(lines)
        markup = Markup(inline_keyboard=rows)
    if edit:
        await target.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


def channel_kb(ch: RequiredChannel) -> Markup:
    rows = [
        [Btn(text="⏸ To'xtatish" if ch.is_active else "▶️ Yoqish", callback_data=f"chx:{ch.id}")],
    ]
    if ch.kind != "public":
        rows[0].append(Btn(text="🔄 Havolani yangilash", callback_data=f"chl:{ch.id}"))
    rows.append(
        [Btn(text="🗑 O'chirish", callback_data=f"chd:{ch.id}"), Btn(text="🔙 Orqaga", callback_data="chlist")]
    )
    return Markup(inline_keyboard=rows)


async def show_channel(target: Message, session: AsyncSession, channel_id: int) -> None:
    ch = await session.get(RequiredChannel, channel_id)
    if not ch:
        return await target.edit_text("😕 Topilmadi.")
    requests = ""
    if ch.kind == "join_request":
        n = await session.scalar(select(func.count(JoinRequest.id)).where(JoinRequest.chat_id == ch.chat_id))
        requests = f"\n📝 Qayd etilgan zayavkalar: {n}"
    text = (
        f"📢 <b>{esc(ch.title)}</b>\n"
        f"🆔 <code>{ch.chat_id}</code>\n"
        f"🏷 Turi: {KIND_LABEL[ch.kind]}\n"
        f"📶 Holat: {'✅ faol' if ch.is_active else '⏸ to`xtatilgan'}\n"
        f"🔗 {ch.invite_link or '—'}{requests}"
    )
    await target.edit_text(text, reply_markup=channel_kb(ch), disable_web_page_preview=True)


@router.callback_query(F.data == "chlist")
async def back_to_list(call: CallbackQuery, session: AsyncSession) -> None:
    await show_list(call.message, session, edit=True)
    await call.answer()


@router.callback_query(F.data.regexp(r"^ch:\d+$"))
async def open_channel(call: CallbackQuery, session: AsyncSession) -> None:
    await show_channel(call.message, session, int(call.data.split(":")[1]))
    await call.answer()


@router.callback_query(F.data.startswith("chx:"))
async def toggle_channel(call: CallbackQuery, session: AsyncSession) -> None:
    ch = await session.get(RequiredChannel, int(call.data.split(":")[1]))
    if not ch:
        return await call.answer("Topilmadi", show_alert=True)
    ch.is_active = not ch.is_active
    await log_action(session, call.from_user.id, "channel.toggle", "channel", ch.id, {"active": ch.is_active})
    await session.flush()
    await show_channel(call.message, session, ch.id)
    await call.answer()


@router.callback_query(F.data.startswith("chd:"))
async def delete_channel(call: CallbackQuery, session: AsyncSession) -> None:
    parts = call.data.split(":")
    ch = await session.get(RequiredChannel, int(parts[1]))
    if not ch:
        return await call.answer("Topilmadi", show_alert=True)
    if len(parts) == 2:  # tasdiqlash so'raladi
        kb = Markup(
            inline_keyboard=[
                [Btn(text="✅ Ha, o'chirish", callback_data=f"chd:{ch.id}:ok"), Btn(text="🚫 Yo'q", callback_data=f"ch:{ch.id}")]
            ]
        )
        await call.message.edit_text(f"⚠️ <b>{esc(ch.title)}</b> majburiy kanallardan o'chirilsinmi?", reply_markup=kb)
        return await call.answer()
    await session.execute(delete(JoinRequest).where(JoinRequest.chat_id == ch.chat_id))
    await session.execute(delete(RequiredChannel).where(RequiredChannel.id == ch.id))
    await log_action(session, call.from_user.id, "channel.delete", "channel", ch.id, {"chat_id": ch.chat_id})
    await call.answer("🗑 O'chirildi")
    await show_list(call.message, session, edit=True)


@router.callback_query(F.data.startswith("chl:"))
async def renew_link(call: CallbackQuery, session: AsyncSession) -> None:
    ch = await session.get(RequiredChannel, int(call.data.split(":")[1]))
    if not ch:
        return await call.answer("Topilmadi", show_alert=True)
    try:
        link = await call.bot.create_chat_invite_link(
            ch.chat_id, name="KinoBot", creates_join_request=(ch.kind == "join_request")
        )
    except TelegramAPIError as e:
        return await call.answer(f"❌ Havola yaratilmadi: {e}", show_alert=True)
    ch.invite_link = link.invite_link
    await session.flush()
    await show_channel(call.message, session, ch.id)
    await call.answer("✅ Yangi havola yaratildi")


# ---------------------------------------------------------------- qo'shish

@router.message(text_is("ac_add"))
async def add_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddChannel.ref)
    await message.answer(
        "📢 <b>Kanal qo'shish</b>\n\n"
        "Quyidagilardan birini yuboring:\n"
        "• kanaldan <b>forward</b> qilingan istalgan post\n"
        "• <code>@kanal_username</code> yoki <code>t.me/kanal</code>\n"
        "• kanal ID si (<code>-100...</code>)\n\n"
        "⚠️ Bot avval shu kanalda <b>admin</b> bo'lishi kerak "
        "(yopiq/zayavkali kanal uchun «Foydalanuvchilarni taklif qilish» huquqi bilan).",
        reply_markup=cancel_kb(),
    )


def _parse_ref(message: Message) -> int | str | None:
    origin = message.forward_origin
    if isinstance(origin, MessageOriginChannel):
        return origin.chat.id
    text = (message.text or "").strip()
    if re.fullmatch(r"-?\d{5,}", text):
        return int(text)
    m = re.fullmatch(r"(?:https?://)?t\.me/([A-Za-z][A-Za-z0-9_]{3,})/?", text)
    if m:
        return "@" + m.group(1)
    if re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{3,}", text):
        return text
    return None


@router.message(AddChannel.ref)
async def add_resolve(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if (message.text or "").strip() in MENU_TEXTS:
        await state.clear()
        return await message.answer("🚫 Bekor qilindi. Tugmani qayta bosing.", reply_markup=section_kb())
    ref = _parse_ref(message)
    if ref is None:
        return await message.answer(
            "⚠️ Tushunmadim. Kanaldan post forward qiling, @username yoki ID yuboring.\n"
            "Yopiq kanal havolasi (t.me/+...) bo'yicha topib bo'lmaydi — forward qiling.",
            reply_markup=cancel_kb(),
        )
    try:
        chat = await message.bot.get_chat(ref)
    except TelegramAPIError as e:
        return await message.answer(f"❌ Kanal topilmadi: {e}", reply_markup=cancel_kb())
    if chat.type not in ("channel", "supergroup", "group"):
        return await message.answer("⚠️ Bu kanal yoki guruh emas.", reply_markup=cancel_kb())
    if await session.scalar(select(RequiredChannel.id).where(RequiredChannel.chat_id == chat.id)):
        await state.clear()
        return await message.answer("ℹ️ Bu kanal allaqachon qo'shilgan.", reply_markup=section_kb())

    me = await message.bot.me()
    try:
        member = await message.bot.get_chat_member(chat.id, me.id)
    except TelegramAPIError as e:
        return await message.answer(f"❌ Botning kanaldagi holatini bilib bo'lmadi: {e}", reply_markup=cancel_kb())
    if member.status not in ("administrator", "creator"):
        return await message.answer(
            f"❌ Bot <b>{esc(chat.title)}</b> kanalida admin emas. Botni admin qiling va qayta yuboring.",
            reply_markup=cancel_kb(),
        )

    await state.update_data(chat_id=chat.id, title=chat.title or str(chat.id), username=chat.username)
    await state.set_state(AddChannel.kind)
    rows = []
    if chat.username:
        rows.append([Btn(text="🌐 Ochiq (username bor)", callback_data="ak:public")])
    rows.append([Btn(text="🔒 Yopiq (taklif havolasi)", callback_data="ak:private")])
    rows.append([Btn(text="📝 Zayavkali (so'rov bilan qo'shilish)", callback_data="ak:join_request")])
    rows.append([Btn(text="🚫 Bekor qilish", callback_data="chcancel")])
    await message.answer(
        f"✅ Topildi: <b>{esc(chat.title)}</b>\n\nKanal turini tanlang:", reply_markup=Markup(inline_keyboard=rows)
    )


@router.callback_query(AddChannel.kind, F.data.startswith("ak:"))
async def add_kind(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    kind = call.data.split(":")[1]
    data = await state.get_data()
    if kind == "public":
        link = f"https://t.me/{data['username']}"
    else:
        try:
            created = await call.bot.create_chat_invite_link(
                data["chat_id"], name="KinoBot", creates_join_request=(kind == "join_request")
            )
        except TelegramAPIError as e:
            await call.answer()
            return await call.message.answer(
                f"❌ Taklif havolasi yaratilmadi: {e}\n\nBotga «Foydalanuvchilarni taklif qilish» huquqini bering va qayta urinib ko'ring."
            )
        link = created.invite_link

    ch = RequiredChannel(
        chat_id=data["chat_id"], title=data["title"], username=data.get("username"), kind=kind, invite_link=link,
        sort=int(await session.scalar(select(func.coalesce(func.max(RequiredChannel.sort), 0))) or 0) + 1,
    )
    session.add(ch)
    await session.flush()
    await log_action(session, call.from_user.id, "channel.create", "channel", ch.id, {"chat_id": ch.chat_id, "kind": kind})
    await state.clear()
    await call.message.edit_text(f"✅ <b>{esc(ch.title)}</b> majburiy kanallarga qo'shildi ({KIND_LABEL[kind]}).")
    await call.message.answer("📢 Qo'shildi!", reply_markup=section_kb())
    await show_list(call.message, session)
    await call.answer()
