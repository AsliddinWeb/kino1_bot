"""Asosiy menyu testi: qisqa menyu, profil ichida taklif/promo, sozlamalar (til), eski tugmalar.

    docker compose run --rm --no-deps -e THROTTLE_LIMIT=1000 -v "$PWD/tests:/app/tests" bot python -m tests.smoke_menu
"""
import asyncio

from aiogram import Bot
from redis.asyncio import Redis
from sqlalchemy import delete

from app.config import settings
from app.db.models import User
from app.db.session import session_factory
from app.main import build_dispatcher
from tests.smoke import SENT, FakeSession, cb_update, msg_update

SUPER = next(iter(settings.superusers))
USER = 555000777


def last_kb():
    """Oxirgi yuborilgan xabardagi reply-klaviatura (matnlar qatorlari)."""
    for n, d in reversed(SENT):
        kb = (d.get("reply_markup") or {}).get("keyboard")
        if n == "SendMessage" and kb:
            return [[b["text"] for b in row] for row in kb]
    return None


def inline_of(name="SendMessage"):
    for n, d in reversed(SENT):
        kb = (d.get("reply_markup") or {}).get("inline_keyboard")
        if n == name and kb:
            return [[(b["text"], b.get("callback_data")) for b in row] for row in kb]
    return None


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    async def feed(update_obj, label):
        SENT.clear()
        await dp.feed_update(bot, update_obj)
        print(f"✅ {label}: {[(n, (d.get('text') or '')[:34]) for n, d in SENT]}")

    async with session_factory() as s:
        await s.execute(delete(User).where(User.id == USER))
        await s.commit()

    # ---- asosiy menyu tartibi
    await feed(msg_update(USER, "/start"), "/start")
    await feed(cb_update(USER, "lang:uz"), "til: uz")
    kb = last_kb()
    assert kb == [["🎬 Kino qidirish"], ["💎 VIP obuna", "👤 Profilim"], ["⚙️ Sozlamalar", "📞 Aloqa"]], kb
    flat = [b for row in kb for b in row]
    assert len(flat) == 5 and not any(x in flat for x in ("🤝 Do'stlarni taklif qilish", "🎟 Promo-kod", "🌐 Til")), flat
    print("✅ menyu: Kino qidirish alohida qatorda, jami 5 ta tugma (avval 7 ta edi)")

    # ---- profil: ichida taklif va promo
    await feed(msg_update(USER, "👤 Profilim"), "profil")
    assert inline_of() == [[("🤝 Do'stlarni taklif qilish", "ref:open")], [("🎟 Promo-kod", "promo:enter")]], inline_of()
    await feed(cb_update(USER, "ref:open"), "profil → do'stlarni taklif qilish")
    assert any("start=ref_" in x for x in texts()), SENT
    await feed(cb_update(USER, "promo:enter"), "profil → promo-kod")
    assert any("Promo-kodni yuboring" in x for x in texts()), SENT
    await feed(cb_update(USER, "promo:cancel"), "promo bekor")

    # ---- sozlamalar: til
    await feed(msg_update(USER, "⚙️ Sozlamalar"), "sozlamalar")
    assert any("Til: 🇺🇿 O'zbekcha" in x for x in texts()), SENT
    assert any("Bildirishnomalar: ✅ yoqilgan" in x for x in texts()), SENT
    assert inline_of() == [[("🌐 Tilni o'zgartirish", "set:lang")], [("🔕 Bildirishnomalarni o'chirish", "set:notify")]], inline_of()
    await feed(cb_update(USER, "set:notify"), "eslatmalarni o'chirish")
    edited = [d for n, d in SENT if n == "EditMessageText"][-1]
    assert "Bildirishnomalar: ❌ o'chirilgan" in edited["text"] and "set:notify" in str(edited["reply_markup"]), edited
    assert "🔔 Bildirishnomalarni yoqish" in str(edited["reply_markup"]), edited
    async with session_factory() as s:
        assert (await s.get(User, USER)).notify_reminders is False
    await feed(cb_update(USER, "set:notify"), "eslatmalarni qayta yoqish")
    async with session_factory() as s:
        assert (await s.get(User, USER)).notify_reminders is True
    print("✅ sozlamalarda eslatmalarni o'chirish/yoqish ishlaydi")
    await feed(cb_update(USER, "set:lang"), "sozlamalar → til tanlash")
    assert inline_of("EditMessageText") == [[("🇺🇿 O'zbekcha", "lang:uz"), ("🇷🇺 Русский", "lang:ru")]], SENT
    await feed(cb_update(USER, "lang:ru"), "til: ru → menyu ruscha")
    kb = last_kb()
    assert kb == [["🎬 Поиск фильма"], ["💎 VIP подписка", "👤 Мой профиль"], ["⚙️ Настройки", "📞 Связь"]], kb
    print("✅ til almashtirilgach klaviatura darhol ruscha bo'ldi")
    await feed(msg_update(USER, "⚙️ Настройки"), "ruscha: sozlamalar")
    assert any("Язык: 🇷🇺 Русский" in x for x in texts()), SENT
    await feed(msg_update(USER, "👤 Мой профиль"), "ruscha: profil")
    assert inline_of() == [[("🤝 Пригласить друзей", "ref:open")], [("🎟 Промокод", "promo:enter")]], inline_of()
    await feed(cb_update(USER, "set:lang"), "ruscha: til tanlash", )
    await feed(cb_update(USER, "lang:uz"), "til: uz ga qaytish")

    # ---- eski klaviaturadagi tugmalar (foydalanuvchida eski menyu turgan bo'lishi mumkin) hali ishlaydi
    await feed(msg_update(USER, "🤝 Do'stlarni taklif qilish"), "eski tugma: taklif")
    assert any("start=ref_" in x for x in texts()), SENT
    await feed(msg_update(USER, "🎟 Promo-kod"), "eski tugma: promo")
    assert any("Promo-kodni yuboring" in x for x in texts()), SENT
    await feed(cb_update(USER, "promo:cancel"), "promo bekor")
    await feed(msg_update(USER, "🌐 Til"), "eski tugma: til")
    assert any("Tilni tanlang" in x for x in texts()), SENT
    print("✅ eski klaviaturadagi tugmalar ham ishlayapti")

    # ---- admin uchun qo'shimcha qator
    await feed(msg_update(SUPER, "/start"), "superuser /start")
    await feed(cb_update(SUPER, "lang:uz"), "superuser til")
    kb = last_kb()
    assert kb[-1] == ["🛠 Admin panel"] and len(kb) == 4, kb
    await feed(msg_update(SUPER, "⚙️ Sozlamalar"), "admin: foydalanuvchi sozlamalari (admin panel emas)")
    assert any("Til:" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "🛠 Admin panel"), "admin panel")
    assert any("Admin panel" in x for x in texts()), SENT
    await feed(msg_update(SUPER, "🛠 Bot sozlamalari"), "admin: bot sozlamalari (alohida bo'lim)")
    assert any("To'lov eslatma vaqtlari" in x for x in texts()) and not any("Til:" in x for x in texts()), SENT
    # tugma matnlari bir-biriga to'g'ri kelmasligi shart (aks holda admin paneli foydalanuvchi tugmasini yutib yuboradi)
    from app.locales import all_langs
    from app.locales.uz import T as UZ
    user_keys = [k for k in UZ if k.startswith("btn_")]
    admin_keys = [k for k in UZ if k.startswith(("adm_", "am_", "ac_", "pl_", "cd_", "pm_", "rf_", "pr_", "ad_", "us_", "bn_", "ax_", "bc_"))]
    clash = {UZ[a] for a in admin_keys} & {x for k in user_keys for x in all_langs(k)}
    assert not clash, f"admin va foydalanuvchi tugmalari matni bir xil: {clash}"
    print("✅ admin va foydalanuvchi tugma matnlari bir-biriga to'g'ri kelmaydi")

    async with session_factory() as s:
        await s.execute(delete(User).where(User.id.in_([USER, SUPER])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
