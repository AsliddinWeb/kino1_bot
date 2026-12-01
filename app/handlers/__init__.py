from aiogram import F, Router

from app.handlers import errors
from app.handlers.admin import router as admin_router
from app.handlers.user import router as user_router


def build_router() -> Router:
    root = Router(name="root")
    # Xabarlar faqat shaxsiy chatda ishlanadi: bot admin bo'lgan guruhga yozilgan har xabarga javob bermasin.
    # (Cheklar guruhidagi tugmalar — callback, ularga bu filtr ta'sir qilmaydi.)
    root.message.filter(F.chat.type == "private")
    root.include_router(errors.router)
    # Admin handlerlari avval: ularning tugma matnlari foydalanuvchi handlerlaridan ustun bo'lsin
    root.include_router(admin_router)
    root.include_router(user_router)
    return root
