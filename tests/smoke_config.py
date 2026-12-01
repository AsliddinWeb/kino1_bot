"""Sozlamalarni tekshirish (check_settings) testi.

    docker compose run --rm --no-deps -v "$PWD/tests:/app/tests" bot python -m tests.smoke_config
"""
from app.config import Settings, check_settings

GOOD = dict(
    bot_token="1234567890:AAH_abcdefghijklmnopqrstuvwxyz123456",
    superuser_ids="111111111",
    bot_mode="webhook",
    webhook_base_url="https://kino1.neonsoft.uz",
    webhook_secret="a" * 24,
    storage_channel_ids="-1001234567890",
    payment_admin_chat_id=-1009990000001,
    database_url="postgresql+asyncpg://kino:s3cretvalue@db:5432/kino",
)


def check(**override):
    cfg = Settings(**{**GOOD, **override}, _env_file=None)
    return check_settings(cfg)


def expect(label, errors_part=None, warnings_part=None, **override):
    errors, warnings = check(**override)
    if errors_part is None:
        assert not errors, f"{label}: xato bo'lmasligi kerak edi: {errors}"
    else:
        assert any(errors_part in e for e in errors), f"{label}: '{errors_part}' xatosi kutilgan, bor: {errors}"
    if warnings_part:
        assert any(warnings_part in w for w in warnings), f"{label}: '{warnings_part}' ogohlantirishi kutilgan, bor: {warnings}"
    print(f"✅ {label}")


expect("to'g'ri sozlama — xato ham, ogohlantirish ham yo'q")
assert check() == ([], []), check()

expect("noto'g'ri token", "BOT_TOKEN", bot_token="123:abc")
expect("superuser yo'q", "SUPERUSER_IDS", superuser_ids="")
expect("noto'g'ri rejim", "BOT_MODE", bot_mode="magic")
expect("webhook: http:// (https emas)", "WEBHOOK_BASE_URL", webhook_base_url="http://kino1.neonsoft.uz")
expect("webhook: bo'sh domen", "WEBHOOK_BASE_URL", webhook_base_url="")
expect("webhook: qisqa secret", "WEBHOOK_SECRET", webhook_secret="short")
expect("webhook: secret da taqiqlangan belgi", "WEBHOOK_SECRET", webhook_secret="abc def/ghi?" + "x" * 12)
expect("polling rejimida webhook sozlamalari shart emas", None, bot_mode="polling", webhook_base_url="", webhook_secret="")
expect("STORAGE_CHANNEL_IDS bo'sh — normal (kanallar admin paneldan qo'shiladi)", None, storage_channel_ids="")
assert check(storage_channel_ids="") == ([], []), "bo'sh STORAGE_CHANNEL_IDS ogohlantirish bermasligi kerak"
expect("PAYMENT_ADMIN_CHAT_ID bo'sh — normal (guruh admin paneldan tanlanadi)", None, payment_admin_chat_id="")
assert check(payment_admin_chat_id="") == ([], [])
expect("standart baza paroli — ogohlantirish", None, "POSTGRES_PASSWORD",
       database_url="postgresql+asyncpg://kino:change-me@db:5432/kino")

# webhook manzili to'g'ri yig'ilishi
cfg = Settings(**GOOD, _env_file=None)
assert cfg.webhook_url == f"https://kino1.neonsoft.uz/webhook/{'a' * 24}", cfg.webhook_url
print("✅ webhook_url to'g'ri yig'ildi")
print("\nHAMMASI OK")
