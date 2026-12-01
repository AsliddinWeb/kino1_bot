from aiogram import Router

from app.handlers.user import chat_member, language, menu, movie, promo, referral, settings, start, subscription, vip

router = Router(name="user")
router.include_router(chat_member.router)
router.include_router(start.router)
router.include_router(language.router)
router.include_router(subscription.router)
router.include_router(movie.router)
router.include_router(vip.router)
router.include_router(referral.router)
router.include_router(promo.router)
router.include_router(settings.router)
router.include_router(menu.router)  # eng oxirida: fallback handler shu yerda
