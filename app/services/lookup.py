"""Admin uchun foydalanuvchini topish: ID, @username, forward yoki «Telegramdan tanlash» tugmasi orqali."""
import re

from aiogram.types import KeyboardButton, KeyboardButtonRequestUsers, Message, MessageOriginUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User

PICK_TEXT = "👤 Telegramdan tanlash"
PICK_USER, PICK_ADMIN, PICK_BAN = 1, 2, 3   # request_id: tanlov qaysi bo'limdan kelgani


def pick_button(request_id: int) -> KeyboardButton:
    """Telegramning o'z tanlash oynasi. Foydalanuvchi forward'da akkauntini yashirgan bo'lsa ham ID keladi."""
    return KeyboardButton(
        text=PICK_TEXT,
        request_users=KeyboardButtonRequestUsers(
            request_id=request_id, user_is_bot=False, max_quantity=1, request_name=True, request_username=True
        ),
    )


def not_found_text(message: Message) -> str:
    """Nega topilmagani: forward'da akkaunt yashirilganmi yoki odam haqiqatan bazada yo'qmi."""
    if message.forward_origin and not isinstance(message.forward_origin, MessageOriginUser):
        return (
            "🔒 Bu forward'da yuboruvchining ID si yo'q: u Telegram maxfiylik sozlamalarida akkauntini yashirgan "
            "(yoki xabar kanal/guruh nomidan yozilgan).\n\n"
            f"👇 Pastdagi <b>{PICK_TEXT}</b> tugmasi orqali tanlang yoki <b>ID</b> / <b>@username</b> yuboring."
        )
    return (
        "😕 Foydalanuvchi topilmadi. U botga /start bosganmi, ID yoki @username to'g'rimi — tekshiring.\n\n"
        f"👇 Yoki pastdagi <b>{PICK_TEXT}</b> tugmasi orqali tanlang."
    )


async def resolve_user(session: AsyncSession, message: Message, create_stub: bool = False) -> User | None:
    """Topilmasa None. create_stub=True bo'lsa, ID bo'yicha noma'lum foydalanuvchi uchun yozuv yaratadi
    (hali botga kirmaganlarni oldindan banlash / admin qilish uchun)."""
    if message.users_shared:
        u = message.users_shared.users[0]
        name = " ".join(x for x in (u.first_name, u.last_name) if x)
        return await _by_id(session, u.user_id, create_stub, name, u.username)
    origin = message.forward_origin
    if isinstance(origin, MessageOriginUser):
        sender = origin.sender_user
        return await _by_id(session, sender.id, create_stub, sender.full_name, sender.username)
    if origin:
        return None   # yuboruvchi yashirin: xabar matnini ID/username deb o'qisak, begona odam topilib qolardi

    text = (message.text or "").strip()
    if re.fullmatch(r"\d{4,15}", text):
        return await _by_id(session, int(text), create_stub, "")
    m = re.fullmatch(r"@?([A-Za-z][A-Za-z0-9_]{3,31})", text)
    if m:
        return await session.scalar(select(User).where(func.lower(User.username) == m.group(1).lower()))
    return None


async def _by_id(
    session: AsyncSession, user_id: int, create_stub: bool, name: str, username: str | None = None
) -> User | None:
    user = await session.get(User, user_id)
    if user is None and create_stub:
        user = User(id=user_id, full_name=name, username=username)
        session.add(user)
        await session.flush()
    return user
