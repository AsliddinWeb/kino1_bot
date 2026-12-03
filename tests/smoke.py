"""Smoke-test: dispatcherga soxta update'lar yuboradi, Telegram'ga chiqmaydi.

Ishga tushirish (docker compose db+redis ishlab turganda):
    docker compose run --rm --no-deps -v "$PWD/tests:/app/tests" bot python -m tests.smoke
"""
import asyncio
import atexit
import os
import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import (
    BotFullInfo, CallbackQuery, Chat, ChatInviteLink, ChatMemberAdministrator, ChatMemberLeft, ChatMemberMember, Document,
    Message, MessageId, PhotoSize, Update, User as TgUser, Video,
)
from redis.asyncio import Redis
from sqlalchemy import delete

from app.config import settings
from app.db.models import Ban, User
from app.db.session import session_factory
from app.main import build_dispatcher
from app.utils.text import tg_len

SENT: list[tuple[str, dict]] = []
_mid = 1000

# ---- HTML tekshiruvchi: Telegram HTML rejimidagidek. Xato bo'lsa haqiqiy Telegram xabarni umuman yubormaydi.
TG_TAGS = ("b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "span", "tg-spoiler", "a", "code", "pre",
           "blockquote", "tg-emoji")
HTML_ERRORS: list[str] = []          # kutilmagan xatolar — test oxirida yiqiladi
EXPECTED_HTML_ERRORS: list[str] = []
EXPECT_BAD_HTML = False              # test ataylab noto'g'ri HTML yuborayotganda True qiladi


class _TagChecker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in TG_TAGS:
            self.errors.append(f"ruxsat etilmagan teg <{tag}>")
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"noto'g'ri yopilgan </{tag}>")
        else:
            self.stack.pop()


def html_problem(text: str) -> str | None:
    if m := re.search(r"&(?!(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);)", text):
        return f"yolg'iz '&' ({text[max(0, m.start() - 15):m.start() + 15]!r})"
    if m := re.search(r"<(?!/?(?:%s)\b)" % "|".join(map(re.escape, TG_TAGS)), text):
        return f"yolg'iz '<' ({text[max(0, m.start() - 15):m.start() + 15]!r})"
    checker = _TagChecker()
    checker.feed(text)
    checker.close()
    if checker.errors:
        return checker.errors[0]
    if checker.stack:
        return f"yopilmagan teg <{checker.stack[-1]}>"
    return None


@atexit.register
def _fail_on_html_errors() -> None:
    if HTML_ERRORS:
        print(f"❌ HTML XATOLARI ({len(HTML_ERRORS)}): " + " | ".join(HTML_ERRORS[:5]))
        os._exit(1)

# Kanal testlari uchun sozlanadigan "Telegram holati"
FAKE_CHATS: dict = {}                     # chat_id yoki "@username" -> Chat
FAKE_MEMBERS: dict[tuple[int, int], str] = {}  # (chat_id, user_id) -> status
FAKE_BROKEN: set[int] = set()             # get_chat_member xato beradigan kanallar
FAKE_BOT_NOT_ADMIN: set[int] = set()      # bot admin bo'lmagan kanallar
FAKE_FORBIDDEN: set[int] = set()          # botni bloklagan foydalanuvchilar (SendMessage/CopyMessage xato beradi)
FAKE_SOURCE_GONE: set[int] = set()        # shu chat_id DAN nusxalab bo'lmaydi (kanaldagi post o'chirilgan)
FAKE_COPY_FAIL: set[int] = set()          # shu chat_id ga CopyMessage xato beradi (kanalga yuborib bo'lmaydi)
FAKE_RETRY: dict[int, int] = {}           # chat_id -> nechta marta RetryAfter (flood) xatosi berilsin


def _member(status: str, uid: int):
    user = TgUser(id=uid, is_bot=uid == 1, first_name="U")
    if status == "administrator":
        # aiogram versiyasiga qarab majburiy maydonlar farq qiladi, shuning uchun validatsiyasiz
        return ChatMemberAdministrator.model_construct(status="administrator", user=user, can_invite_users=True, can_post_messages=True)
    if status == "member":
        return ChatMemberMember(status="member", user=user)
    return ChatMemberLeft(status="left", user=user)


class FakeSession(BaseSession):
    async def close(self): ...

    async def stream_content(self, *a, **kw):  # pragma: no cover
        yield b""

    async def make_request(self, bot, method: TelegramMethod, timeout=None):
        global _mid
        data = method.model_dump(exclude_none=True)
        name = type(method).__name__
        for field, limit in (("text", 4096), ("caption", 1024)):
            value = data.get(field)
            if isinstance(value, str):
                problem = html_problem(value) or (
                    f"{field} juda uzun ({tg_len(value)} > {limit})" if tg_len(value) > limit else None
                )
                if problem:
                    (EXPECTED_HTML_ERRORS if EXPECT_BAD_HTML else HTML_ERRORS).append(f"{name}: {problem}")
                    if not EXPECT_BAD_HTML:
                        print(f"❌ HTML XATO ({name}): {problem}")
                    raise TelegramBadRequest(method=method, message=f"Bad Request: can't parse entities: {problem}")
        if name == "SendMessage" and data.get("chat_id") in FAKE_FORBIDDEN:
            raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked by the user")
        if name != "CopyMessage":
            SENT.append((name, data))
        if name in ("SendMessage", "EditMessageText", "SendPhoto", "SendDocument"):
            _mid += 1
            return Message(
                message_id=_mid, date=datetime.now(timezone.utc),
                chat=Chat(id=data.get("chat_id", 1), type="private"), text=data.get("text", ""),
            )
        if name == "CopyMessage":
            chat = data.get("chat_id")
            if data.get("from_chat_id") in FAKE_SOURCE_GONE:
                raise TelegramBadRequest(method=method, message="Bad Request: message to copy not found")
            if chat in FAKE_COPY_FAIL:
                raise TelegramBadRequest(method=method, message="Bad Request: not enough rights to send messages to the chat")
            if chat in FAKE_FORBIDDEN:
                raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked by the user")
            if FAKE_RETRY.get(chat):
                FAKE_RETRY[chat] -= 1
                raise TelegramRetryAfter(method=method, message="Flood control", retry_after=0)
            SENT.append((name, data))
            _mid += 1
            return MessageId(message_id=_mid)
        if name == "GetMe":  # haqiqiy Telegram BotFullInfo qaytaradi (active_usernames bilan)
            return BotFullInfo.model_construct(
                id=1, is_bot=True, first_name="Kino", username="kinotestbot", active_usernames=None
            )
        if name == "GetChat":
            ref = data["chat_id"]
            if ref not in FAKE_CHATS:
                raise TelegramBadRequest(method=method, message="Bad Request: chat not found")
            return FAKE_CHATS[ref]
        if name == "GetChatMember":
            cid, uid = data["chat_id"], data["user_id"]
            if cid in FAKE_BROKEN:
                raise TelegramBadRequest(method=method, message="Bad Request: chat not found")
            return _member(FAKE_MEMBERS.get((cid, uid), "administrator" if uid == 1 and cid not in FAKE_BOT_NOT_ADMIN else "left"), uid)
        if name == "CreateChatInviteLink":
            return ChatInviteLink(
                invite_link=f"https://t.me/+inv{abs(data['chat_id'])}{'jr' if data.get('creates_join_request') else ''}",
                creator=TgUser(id=1, is_bot=True, first_name="Kino"), creates_join_request=bool(data.get("creates_join_request")),
                is_primary=False, is_revoked=False,
            )
        return True


def msg_update(uid: int, text: str, uid_name="Tester") -> Update:
    global _mid
    _mid += 1
    return Update(
        update_id=_mid,
        message=Message(
            message_id=_mid, date=datetime.now(timezone.utc),
            chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name=uid_name, username=f"u{uid}"),
            text=text,
            entities=[{"type": "bot_command", "offset": 0, "length": 6}] if text.startswith("/start") else None,
        ),
    )


def video_update(uid: int, width: int = 1, height: int = 1) -> Update:
    global _mid
    _mid += 1
    return Update(
        update_id=_mid,
        message=Message(
            message_id=_mid, date=datetime.now(timezone.utc),
            chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name="Admin", username=f"u{uid}"),
            video=Video(file_id=f"vid{_mid}", file_unique_id=f"uq{_mid}", width=width, height=height, duration=1),
        ),
    )


def photo_update(uid: int) -> Update:
    global _mid
    _mid += 1
    return Update(
        update_id=_mid,
        message=Message(
            message_id=_mid, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name="Tester", username=f"u{uid}"),
            photo=[PhotoSize(file_id=f"photo{_mid}", file_unique_id=f"pu{_mid}", width=10, height=10)],
        ),
    )


def document_update(uid: int, mime: str) -> Update:
    global _mid
    _mid += 1
    return Update(
        update_id=_mid,
        message=Message(
            message_id=_mid, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"),
            from_user=TgUser(id=uid, is_bot=False, first_name="Tester", username=f"u{uid}"),
            document=Document(file_id=f"doc{_mid}", file_unique_id=f"du{_mid}", mime_type=mime),
        ),
    )


def cb_update(uid: int, data: str) -> Update:
    global _mid
    _mid += 1
    tg = TgUser(id=uid, is_bot=False, first_name="Tester", username=f"u{uid}")
    return Update(
        update_id=_mid,
        callback_query=CallbackQuery(
            id=str(_mid), from_user=tg, chat_instance="x", data=data,
            message=Message(message_id=_mid, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"), text="x", from_user=TgUser(id=1, is_bot=True, first_name="bot")),
        ),
    )


def last_texts(n=None):
    """Oxirgi feed'da yuborilgan barcha matnlar (SENT har feed oldidan tozalanadi)."""
    return [d.get("text", "") for name, d in SENT if "text" in d]


async def main():
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()
    dp = build_dispatcher(redis)
    bot = Bot(settings.bot_token, session=FakeSession())
    admin_id = next(iter(settings.superusers))
    uid, banned_uid = 777000001, 777000002
    ok = True

    async def feed(update, label):
        nonlocal ok
        SENT.clear()
        try:
            await dp.feed_update(bot, update)
            print(f"✅ {label}: {[ (n, d.get('text','')[:50]) for n, d in SENT ]}")
        except Exception as e:  # noqa
            ok = False
            print(f"❌ {label}: {type(e).__name__}: {e}")
            raise

    # tozalash
    async with session_factory() as s:
        await s.execute(delete(Ban).where(Ban.user_id.in_([uid, banned_uid])))
        await s.execute(delete(User).where(User.id.in_([uid, banned_uid])))
        await s.commit()

    await feed(msg_update(uid, "/start m1234"), "yangi foydalanuvchi /start m1234 → til tanlash")
    assert any("Tilni tanlang" in x for x in last_texts()), SENT
    await feed(cb_update(uid, "lang:ru"), "til: ru")
    assert any("Язык изменён" in x for x in last_texts(3)), SENT
    await feed(msg_update(uid, "👤 Мой профиль"), "ru profil")
    assert any("Ваш профиль" in x for x in last_texts()), SENT
    await feed(msg_update(uid, "123456"), "kod yuborildi (stub)")
    await feed(msg_update(uid, "salom"), "fallback")
    await feed(msg_update(uid, "/admin"), "oddiy user /admin → fallback (ruxsat yo'q)")
    assert not any("Admin panel" in x for x in last_texts()), SENT

    await feed(msg_update(admin_id, "/admin"), "superuser /admin")
    assert any("Admin panel" in x for x in last_texts()), SENT
    await feed(msg_update(admin_id, "🎬 Kinolar"), "admin bo'limi stub")

    # ban
    await feed(msg_update(banned_uid, "/start"), "ikkinchi foydalanuvchi")
    async with session_factory() as s:
        s.add(Ban(user_id=banned_uid, reason="test", expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        await s.commit()
    await feed(msg_update(banned_uid, "salom"), "banlangan foydalanuvchi")
    assert any("bloklangansiz" in x for x in last_texts()), SENT
    await feed(msg_update(banned_uid, "salom 2"), "ban xabari qayta yuborilmaydi (1 soat)")
    assert not SENT, SENT

    # throttling
    SENT.clear()
    for i in range(12):
        await dp.feed_update(bot, msg_update(uid, f"x{i}"))
    print(f"✅ throttling: 12 ta so'rovdan {len([1 for n,_ in SENT if n=='SendMessage'])} tasiga javob berildi")

    async with session_factory() as s:
        await s.execute(delete(Ban).where(Ban.user_id.in_([uid, banned_uid])))
        await s.execute(delete(User).where(User.id.in_([uid, banned_uid])))
        await s.commit()
    await redis.flushdb()
    print("\nHAMMASI OK" if ok else "\nXATO BOR")


if __name__ == "__main__":
    asyncio.run(main())
