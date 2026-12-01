from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.filters import IsAdmin, text_is
from app.keyboards.admin import ADMIN_BUTTON_KEYS, BUTTON_PERMISSION, SUPERUSER_ONLY, admin_menu_kb
from app.keyboards.user import main_menu_kb
from app.locales import t
from app.services.roles import get_permissions

router = Router(name="admin_panel")
router.message.filter(IsAdmin())  # bu routerdagi hamma handler faqat adminlar uchun


async def show_admin_menu(message: Message, session: AsyncSession, is_superuser: bool) -> None:
    perms = await get_permissions(session, message.from_user.id)
    await message.answer(t("uz", "admin_menu"), reply_markup=admin_menu_kb(is_superuser, perms))


@router.message(Command("admin"))
@router.message(text_is("btn_admin"))
@router.message(text_is("am_back"))  # barcha bo'limlardagi «🔙 Admin panel» tugmasi
async def open_panel(message: Message, state: FSMContext, session: AsyncSession, is_superuser: bool) -> None:
    await state.clear()
    await show_admin_menu(message, session, is_superuser)


@router.message(text_is("adm_exit"))
async def exit_panel(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "main_menu"), reply_markup=main_menu_kb(lang, is_admin=True))


# Hali yozilmagan admin bo'limlari uchun vaqtinchalik javob.
# Keyingi bosqichlarda har bo'lim o'z routerida shu handlerdan OLDIN ro'yxatdan o'tadi.
_ALL_ADMIN_TEXTS = {t("uz", k) for k in ADMIN_BUTTON_KEYS}


_TEXT_TO_KEY = {t("uz", k): k for k in ADMIN_BUTTON_KEYS}


@router.message(F.text.in_(_ALL_ADMIN_TEXTS))
async def section_stub(message: Message, session: AsyncSession, is_superuser: bool) -> None:
    """Bo'lim tugmasi bosildi, lekin uni hech bir router qabul qilmadi: ruxsat yo'q yoki bo'lim hali tayyor emas."""
    key = _TEXT_TO_KEY[message.text]
    if key in SUPERUSER_ONLY:
        allowed = is_superuser
    else:
        allowed = BUTTON_PERMISSION[key] in await get_permissions(session, message.from_user.id)
    await message.answer(t("uz", "coming_soon" if allowed else "admin_denied"))
