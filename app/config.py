import re
from functools import cached_property
from zoneinfo import ZoneInfo

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _ids(raw: str) -> list[int]:
    return [int(x) for x in raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str
    bot_mode: str = "polling"  # webhook | polling

    # Vergul bilan ajratilgan ID'lar (.env: SUPERUSER_IDS, STORAGE_CHANNEL_IDS)
    superuser_ids: str = ""
    storage_channel_ids: str = ""
    payment_admin_chat_id: int | None = None

    database_url: str
    redis_url: str = "redis://localhost:6379/0"

    webhook_base_url: str = ""
    webhook_secret: str = ""
    app_port: int = 8095  # faqat compose uchun; konteyner ichida doim 8080

    support_contact: str = "@admin"
    ref_bonus_days: int = 1
    timezone: str = "Asia/Tashkent"
    throttle_limit: int = 6

    @field_validator("payment_admin_chat_id", mode="before")
    @classmethod
    def _empty_to_none(cls, v):
        return None if v in ("", None) else v

    @cached_property
    def superusers(self) -> frozenset[int]:
        return frozenset(_ids(self.superuser_ids))

    @cached_property
    def storage_channels(self) -> list[int]:
        return _ids(self.storage_channel_ids)

    @cached_property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def webhook_path(self) -> str:
        return f"/webhook/{self.webhook_secret}"

    @property
    def webhook_url(self) -> str:
        return f"{self.webhook_base_url.rstrip('/')}{self.webhook_path}"


def check_settings(cfg: "Settings") -> tuple[list[str], list[str]]:
    """Ishga tushishdan oldin sozlamalarni tekshiradi. Qaytaradi: (xatolar, ogohlantirishlar).

    Xatolar bo'lsa bot ishga tushmaydi; ogohlantirishlar faqat logga yoziladi.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", cfg.bot_token):
        errors.append("BOT_TOKEN noto'g'ri ko'rinishda (@BotFather bergan token kerak)")
    if not cfg.superusers:
        errors.append("SUPERUSER_IDS bo'sh: kamida bitta superuser Telegram ID si kerak")
    if cfg.bot_mode not in ("webhook", "polling"):
        errors.append("BOT_MODE faqat 'webhook' yoki 'polling' bo'lishi mumkin")
    if cfg.bot_mode == "webhook":
        if not cfg.webhook_base_url.startswith("https://"):
            errors.append("WEBHOOK_BASE_URL https:// bilan boshlanishi kerak (masalan https://kino1.neonsoft.uz)")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", cfg.webhook_secret):
            errors.append("WEBHOOK_SECRET kamida 16 belgi bo'lishi kerak (faqat lotin harf, raqam, _ va -)")
    if not cfg.storage_channels:
        warnings.append("STORAGE_CHANNEL_IDS bo'sh: videolarni saqlab bo'lmaydi")
    if not cfg.payment_admin_chat_id:
        warnings.append("PAYMENT_ADMIN_CHAT_ID bo'sh: cheklar superuserlarning shaxsiy chatiga tushadi")
    if "change-me" in cfg.database_url or "localtestpass" in cfg.database_url:
        warnings.append("Baza paroli standart/sinov qiymatida — POSTGRES_PASSWORD ni almashtiring")
    return errors, warnings


settings = Settings()  # type: ignore[call-arg]
