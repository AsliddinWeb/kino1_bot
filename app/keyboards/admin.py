from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from app.locales import t

# Faqat superuser ko'radigan bo'limlar
SUPERUSER_ONLY = ("adm_admins", "adm_audit", "adm_maint", "adm_export")

# Tugma -> kerakli ruxsat
BUTTON_PERMISSION = {
    "adm_movies": "movies", "adm_channels": "channels", "adm_cards": "cards", "adm_plans": "plans",
    "adm_payments": "payments", "adm_ads": "ads", "adm_promo": "promo", "adm_referral": "referral",
    "adm_broadcast": "broadcast", "adm_users": "users", "adm_bans": "ban", "adm_stats": "stats",
    "adm_settings": "settings",
}

ADMIN_BUTTON_KEYS = (
    "adm_movies", "adm_channels", "adm_cards", "adm_plans", "adm_payments", "adm_ads", "adm_promo",
    "adm_referral", "adm_broadcast", "adm_users", "adm_bans", "adm_stats", "adm_settings",
    *SUPERUSER_ONLY,
)


def admin_menu_kb(is_superuser: bool, permissions: set[str] | None = None) -> ReplyKeyboardMarkup:
    """Admin menyusi: har admin faqat o'ziga ruxsat berilgan bo'limlarni ko'radi."""
    keys = []
    for k in ADMIN_BUTTON_KEYS:
        if k in SUPERUSER_ONLY:
            if is_superuser:
                keys.append(k)
        elif is_superuser or permissions is None or BUTTON_PERMISSION[k] in permissions:
            keys.append(k)
    buttons = [KeyboardButton(text=t("uz", k)) for k in keys]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([KeyboardButton(text=t("uz", "adm_exit"))])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)
