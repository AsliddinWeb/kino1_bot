from aiogram import Router

from app.handlers.admin import (
    admins, ads, bans, broadcast, cards, channels, movies, panel, payments, plans, promo, referral, settings,
    stats, storage, system, users,
)

router = Router(name="admin")
# Bo'lim routerlari panel'dagi vaqtinchalik "tez orada" javobidan OLDIN turishi shart
router.include_router(movies.router)
router.include_router(storage.router)
router.include_router(channels.router)
router.include_router(payments.router)
router.include_router(plans.router)
router.include_router(cards.router)
router.include_router(referral.router)
router.include_router(promo.router)
router.include_router(ads.router)
router.include_router(users.router)
router.include_router(bans.router)
router.include_router(admins.router)
router.include_router(broadcast.router)
router.include_router(stats.router)
router.include_router(system.router)
router.include_router(settings.router)
router.include_router(panel.router)
