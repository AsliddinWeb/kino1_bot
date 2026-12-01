"""Cheklar guruhi testi: botni guruhga qo'shganda taklif, o'rnatish, supergroupga aylanish, chiqarilish, qo'lda sozlash.

PAYMENT_ADMIN_CHAT_ID BERILMASDAN ishga tushiriladi (guruh admin paneldan tanlanadi):
    docker compose run --rm --no-deps -e THROTTLE_LIMIT=1000 -v "$PWD/tests:/app/tests" bot python -m tests.smoke_paygroup
"""
import asyncio
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import CallbackQuery, Chat, Message, Update, User as TgUser
from redis.asyncio import Redis
from sqlalchemy import delete, select, update

from app.config import settings
from app.db.models import Card, Payment, Plan, Setting, User
from app.db.session import session_factory
from app.main import build_dispatcher
from app.services.seed import seed_defaults
from tests import smoke
from tests.smoke import FAKE_FORBIDDEN, SENT, FakeSession, cb_update, msg_update, photo_update

SUPER = next(iter(settings.superusers))
USER, STRANGER = 444500001, 444500002
G, NEW_G, BAD_G, MANUAL_G = -5001, -1005000000001, -1005000000002, -1005000000003


def texts():
    return [d.get("text") or d.get("caption") or "" for _, d in SENT]


def bot_in_group(chat_id: int, chat_type: str, by: int, old: str, new: str) -> Update:
    smoke._mid += 1
    bot_user = {"id": 1, "is_bot": True, "first_name": "Kino", "username": "kinotestbot"}
    rights = {k: True for k in (
        "can_be_edited", "is_anonymous", "can_manage_chat", "can_delete_messages", "can_manage_video_chats",
        "can_restrict_members", "can_promote_members", "can_change_info", "can_invite_users", "can_post_stories",
        "can_edit_stories", "can_delete_stories", "can_send_welcome_messages", "can_pin_messages",
    )}

    def member(status):
        if status == "administrator":
            return {"status": "administrator", "user": bot_user, **rights}
        return {"status": status, "user": bot_user}

    return Update.model_validate({
        "update_id": smoke._mid,
        "my_chat_member": {
            "chat": {"id": chat_id, "type": chat_type, "title": "Cheklar & <guruh>"},
            "from": {"id": by, "is_bot": False, "first_name": "Adder"},
            "date": int(datetime.now(timezone.utc).timestamp()),
            "old_chat_member": member(old), "new_chat_member": member(new),
        },
    })


def migrate_message(old_id: int, new_id: int) -> Update:
    smoke._mid += 1
    return Update(
        update_id=smoke._mid,
        message=Message(
            message_id=smoke._mid, date=datetime.now(timezone.utc), chat=Chat(id=old_id, type="group", title="G"),
            from_user=TgUser(id=SUPER, is_bot=False, first_name="A"), migrate_to_chat_id=new_id,
        ),
    )


def group_callback(chat_id: int, uid: int, data: str) -> Update:
    smoke._mid += 1
    return Update(
        update_id=smoke._mid,
        callback_query=CallbackQuery(
            id=str(smoke._mid), from_user=TgUser(id=uid, is_bot=False, first_name="A"), chat_instance="g", data=data,
            message=Message(message_id=smoke._mid, date=datetime.now(timezone.utc),
                            chat=Chat(id=chat_id, type="supergroup", title="G"), caption="chek"),
        ),
    )


async def main():
    assert not settings.payment_admin_chat_id, "bu test PAYMENT_ADMIN_CHAT_ID siz ishga tushiriladi"
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())

    async def feed(update_obj, label, quiet=False):
        SENT.clear()
        await dp.feed_update(bot, update_obj)
        if not quiet:
            print(f"✅ {label}: {[(n, d.get('chat_id'), (d.get('text') or d.get('caption') or '')[:30]) for n, d in SENT]}")

    async def setting():
        async with session_factory() as s:
            row = await s.get(Setting, "payment_chat_id")
            return row.value if row else None

    async with session_factory() as s:
        await s.execute(delete(Payment))
        await s.execute(delete(Card))
        await s.execute(delete(Setting).where(Setting.key == "payment_chat_id"))
        await s.execute(delete(User).where(User.id.in_([USER, STRANGER])))
        s.add(Card(bank_name="Humo", number="9860 0000 0000 0000", holder="A"))
        await s.commit()
    await seed_defaults()
    async with session_factory() as s:
        plan = await s.scalar(select(Plan).where(Plan.name_uz == "Kunlik"))

    await feed(msg_update(USER, "/start"), "user", quiet=True)
    await feed(cb_update(USER, "lang:uz"), "til", quiet=True)

    async def buy(label):
        async with session_factory() as s:  # oldingi chek tekshiruvda bo'lsa bot yangi to'lovga ruxsat bermaydi
            await s.execute(update(Payment).where(Payment.user_id == USER, Payment.status == "waiting_review").values(status="rejected"))
            await s.commit()
        await feed(cb_update(USER, f"pl:{plan.id}"), "tarif", quiet=True)
        await feed(photo_update(USER), label)
        return [d["chat_id"] for n, d in SENT if n == "SendPhoto"]

    # ---- hali guruh yo'q: cheklar superuserga
    assert await buy("chek (guruh yo'q)") == [SUPER]

    # ---- botni guruhga qo'shish → taklif
    await feed(bot_in_group(G, "group", STRANGER, "left", "member"), "begona odam botni guruhga qo'shdi")
    assert not [1 for n, d in SENT if n == "SendMessage"], "begona guruh uchun taklif yuborildi"
    await feed(bot_in_group(G, "group", SUPER, "left", "member"), "admin botni guruhga qo'shdi")
    offer = [d for n, d in SENT if n == "SendMessage" and d["chat_id"] == SUPER]
    assert offer and f"pgset:{G}" in str(offer[0]["reply_markup"]) and "&amp; &lt;guruh&gt;" in offer[0]["text"], SENT
    await feed(cb_update(SUPER, f"pgset:{G}"), "taklifni qabul qilish")
    assert any(n == "SendMessage" and d["chat_id"] == G and "cheklar guruhi" in d["text"] for n, d in SENT), SENT
    assert await setting() == str(G)
    assert await buy("chek → guruhga") == [G]
    await feed(bot_in_group(G, "group", SUPER, "left", "member"), "qayta qo'shilsa taklif takrorlanmaydi")
    assert not [1 for n, d in SENT if n == "SendMessage"], SENT

    # ---- guruhda chekni tasdiqlash (guruh tugmasi)
    async with session_factory() as s:
        pay = await s.scalar(select(Payment).where(Payment.user_id == USER, Payment.status == "waiting_review"))
    await feed(group_callback(G, STRANGER, f"pa:{pay.id}"), "guruhda ruxsatsiz odam bosdi")
    assert any(n == "AnswerCallbackQuery" and d.get("show_alert") for n, d in SENT), SENT
    await feed(group_callback(G, SUPER, f"pa:{pay.id}"), "guruhda superuser tasdiqladi")
    async with session_factory() as s:
        assert (await s.get(Payment, pay.id)).status == "approved"
        assert await s.get(User, STRANGER) is None, "guruhda tugma bosgan begona bazaga yozildi"

    # ---- oddiy guruh supergroupga aylandi (ID o'zgaradi)
    await feed(migrate_message(G, NEW_G), "guruh supergroupga aylandi")
    assert not [1 for n, d in SENT if n == "SendMessage"], "bot guruhdagi xizmat xabariga javob berdi"
    assert await setting() == str(NEW_G), await setting()
    assert await buy("chek → yangi ID") == [NEW_G]

    # ---- guruhga yozib bo'lmaydigan holat
    FAKE_FORBIDDEN.add(BAD_G)
    await feed(bot_in_group(BAD_G, "supergroup", SUPER, "left", "member"), "boshqa guruh", quiet=True)
    await feed(cb_update(SUPER, f"pgset:{BAD_G}"), "yozib bo'lmaydigan guruhni tanlash")
    assert any("yuborib bo'lmadi" in x for x in texts()) and await setting() == str(NEW_G), SENT
    FAKE_FORBIDDEN.discard(BAD_G)

    # ---- bot cheklar guruhidan chiqarildi → shaxsiy chat
    await feed(bot_in_group(NEW_G, "supergroup", SUPER, "administrator", "left"), "bot cheklar guruhidan chiqarildi")
    assert any(n == "SendMessage" and d["chat_id"] == SUPER and "chiqarildi" in d["text"] for n, d in SENT), SENT
    assert await setting() == "0"
    assert await buy("chek → yana superuserga") == [SUPER]

    # ---- qo'lda sozlash (🛠 Bot sozlamalari)
    await feed(msg_update(SUPER, "🛠 Bot sozlamalari"), "bot sozlamalari", quiet=True)
    assert any("Cheklar guruhi" in x for x in texts()), SENT
    await feed(cb_update(SUPER, "sge:payment_chat_id"), "qo'lda", quiet=True)
    await feed(msg_update(SUPER, "abc"), "noto'g'ri ID")
    assert any("Guruh ID sini" in x for x in texts()), SENT
    await feed(msg_update(SUPER, str(MANUAL_G)), "to'g'ri ID")
    assert any(n == "SendMessage" and d["chat_id"] == MANUAL_G for n, d in SENT) and await setting() == str(MANUAL_G), SENT
    assert await buy("chek → qo'lda kiritilgan guruh") == [MANUAL_G]
    print("✅ cheklar guruhi: taklif, o'rnatish, supergroup, chiqarilish va qo'lda sozlash ishlaydi")

    async with session_factory() as s:
        await s.execute(delete(Payment))
        await s.execute(delete(Card))
        await s.execute(delete(Setting).where(Setting.key == "payment_chat_id"))
        await s.execute(delete(User).where(User.id.in_([USER, STRANGER])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK")


if __name__ == "__main__":
    asyncio.run(main())
