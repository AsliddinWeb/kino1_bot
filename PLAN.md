# KinoBot — to'liq reja

Stack: **Python 3.12 + aiogram 3**, PostgreSQL, Redis, SQLAlchemy 2 (async) + Alembic, Docker Compose (DigitalOcean Ubuntu).

---

## 1. Biznes mantiq

### 1.1 Foydalanuvchi oqimi
```
Instagram reels: "Kino kodi 1234" → t.me/bot?start=m1234 yoki foydalanuvchi o'zi kod yozadi
        ↓
/start → til tanlash (🇺🇿 / 🇷🇺) → users ga yoziladi (source, referrer saqlanadi)
        ↓
Kod yuboriladi (faqat raqam/kod bilan qidiruv)
        ↓
VIP faolmi? ── ha ──→ kino yuboriladi (protect_content=False, majburiy obunasiz)
        │ yo'q
        ↓
Majburiy kanallarga a'zomi? ── ha ──→ kino yuboriladi (protect_content=True)
        │ yo'q
        ↓
┌─────────────────────────────┐
│ 💎 VIP sotib olish (tepada) │
│ 📢 Kanal 1  📢 Kanal 2 ...  │
│ ✅ Tekshirish               │
└─────────────────────────────┘
"Tekshirish" bosilganda kutilayotgan kod avtomatik yuboriladi (qayta yozish shart emas).
```

### 1.2 VIP imtiyozlari
- Majburiy obunasiz ko'rish
- Reklamasiz (bepul foydalanuvchiga kinodan keyin reklama/VIP taklif posti chiqadi)
- Yuklab olish / forward qilish (bepul foydalanuvchida `protect_content=True`)
- Video sifati hamma uchun bir xil, kunlik limit yo'q

### 1.3 Tariflar (admin paneldan o'zgaradi, `plans` jadvali)
| Tarif | Kun | Narx (boshlang'ich) |
|---|---|---|
| Kunlik | 1 | 3 000 |
| Haftalik | 7 | 15 000 |
| Oylik | 30 | 39 000 |
| Yillik | 365 | 299 000 |
| Umrbod | — (`is_lifetime`) | 499 000 |

VIP faol bo'lsa, yangi xarid `vip_until` ga qo'shiladi (bekor bo'lmaydi). Umrbod VIP bo'lsa, boshqa tarif ko'rsatilmaydi.

### 1.4 To'lov (qo'lda, karta orqali)
1. Tarif tanlanadi → (ixtiyoriy) promo-kod kiritiladi → yakuniy summa ko'rsatiladi.
2. Bot **barcha faol kartalarni** ko'rsatadi (Humo / Uzcard / Uzum / ... ) — nusxalanadigan `code` formatda: karta raqami, egasi, summa, buyurtma raqami.
3. Foydalanuvchi chek yuboradi (rasm yoki fayl). Tugma: `❌ Bekor qilish`.
4. Chek adminlarga tushadi: foydalanuvchi, tarif, summa, promo, chek + `✅ Tasdiqlash` / `❌ Rad etish (sabab bilan)`.
5. Cheklar **admin guruhiga** keladi (`PAYMENT_ADMIN_CHAT_ID`, bot guruhda admin; guruhdagi har bir admin tugmani bosa oladi — bosgan odam bot adminlari ro'yxatida bo'lishi tekshiriladi).
6. Kimdir tasdiqlasa yoki rad etsa, guruhdagi xabar hamma uchun yangilanadi: tugmalar o'chadi, "✅ Tasdiqlandi — @admin, 14:32" yoki "❌ Rad etildi — sabab" yoziladi. Foydalanuvchiga VIP berilgani haqida xabar boradi, referrer bonusi hisoblanadi.
7. Ikki admin bir vaqtda bossa: bazada atomik `UPDATE ... WHERE status='waiting_review'` — faqat biri o'tadi, ikkinchisiga "allaqachon ko'rib chiqilgan" ko'rinadi.

Payment holatlari: `created` → `waiting_review` → `approved` | `rejected` | `cancelled` | `expired`.

### 1.5 Eslatma / marketing xabarlari
Planlovchi (scheduler) har daqiqada DBdagi vaqtlarni tekshiradi (restartda yo'qolmaydi):
- Tarif tanlab chek yubormagan: **15 daqiqa, 2 soat, 24 soat** dan keyin (3 ta, keyin to'xtaydi; chek yuborilsa yoki bekor qilinsa to'xtaydi). Matnlar uz/ru, chegirma bilan.
- Chek yuborilgan, admin 30 daqiqada javob bermagan → adminlarga "kutilayotgan chek" eslatmasi.
- VIP tugashiga **3 kun** va **1 kun** qolganda, tugagan kuni va tugagandan 2 kun keyin (qayta sotib olish taklifi).
- Bloklagan foydalanuvchilarga xabar yuborilmaydi (`is_blocked` belgilanadi).

### 1.6 Majburiy kanallar
Turlari:
| Tur | Qanday tekshiriladi |
|---|---|
| Ochiq (public) | `getChatMember` |
| Yopiq (invite link) | `getChatMember` + bot yaratgan invite link |
| Zayavkali (join request) | `chat_join_request` update'ini ushlab, `join_requests` jadvaliga yozamiz; so'rov yuborgan = obuna bo'lgan hisoblanadi |

- Bot har kanalda admin bo'lishi kerak. Kanal qo'shishda bot buni tekshiradi.
- Admin kanalni forward qilib yoki ID/@username yuborib qo'shadi, bot turini aniqlaydi va link yaratadi.
- Bot kanaldan chiqarilsa/ruxsat yo'qolsa: kanal vaqtincha o'tkazib yuboriladi va adminlarga ogohlantirish boradi (foydalanuvchi bloklanib qolmaydi).
- Ixtiyoriy kanal limiti (N ta a'zo to'lgach avtomatik o'chadi) — keyinroq qo'shish mumkin.

### 1.7 Kino saqlash
- **Yopiq storage kanal(lar)** (botlar admin). Bir nechta storage kanal qo'llab-quvvatlanadi (zaxira uchun; biri bloklansa boshqasidan nusxa).
- Admin kinoni **botga to'g'ridan-to'g'ri yuboradi** (admin akkauntidan 2 GB/4 GB gacha ishlaydi), bot uni `copyMessage` bilan storage kanalga ko'chiradi va `message_id` ni saqlaydi. (Kerak bo'lsa admin storage kanalga o'zi yuklab, botga forward qiladi.)
- Foydalanuvchiga `copyMessage` bilan yuboriladi: "forwarded from" yo'q, manba ko'rinmaydi, yangi caption qo'yish mumkin.
- Bepul foydalanuvchi uchun `protect_content=True`, VIP uchun `False`.

### 1.8 Kino / serial
- **Kod** — avtomatik raqam (1000 dan), admin xohlasa o'zi belgilaydi. Qidiruv faqat kod bilan.
- Ma'lumot: nom (uz/ru), yil, janr(lar), tavsif (uz/ru), poster, davomiyligi.
- **Kino:** poster + ma'lumot xabari, keyin video. Agar bir nechta til varianti bo'lsa (uz dublyaj / rus) — `🇺🇿 / 🇷🇺` tugmalari; foydalanuvchining tili ustuvor.
- **Serial (A varianti):** kod → poster + ma'lumot → `[1-fasl] [2-fasl]` → qismlar tugmalari (sahifalash `◀️ ▶️`) → qism yuboriladi, ostida `⏮ Oldingi | Keyingi ⏭`. Har qismda til variantlari.
- Til variantlari bazada: `video_files` (movie yoki episode, lang, storage_chat_id, message_id).
- Ko'rishlar soni, oxirgi ko'rilgan sana yoziladi (statistika uchun).

### 1.8.1 Faqat VIP uchun kinolar
- `movies.vip_only` (bool). Serialda butun serial yoki alohida qism uchun ham belgilash mumkin (`episodes.vip_only`).
- Admin kino qo'shishda / tahrirlashda `💎 Faqat VIP` tugmasi bilan yoqadi.
- Bepul foydalanuvchi kodni yozsa: poster + ma'lumot ko'rsatiladi, video **yuborilmaydi**. Xabar: "🔒 Bu kino faqat VIP obunachilar uchun" + `💎 VIP sotib olish` tugmasi (tariflar ro'yxatiga olib boradi). Majburiy obuna bu holatda talab qilinmaydi, to'g'ridan-to'g'ri VIP'ga yo'naltiriladi.
- VIP foydalanuvchiga oddiy kino kabi keladi.
- Statistikada: VIP-kino ko'rilishi va undan to'lovga o'tganlar (konversiya).

### 1.9 Referal va promo-kod
**Referal:** `t.me/bot?start=ref_<user_id>`. Taklif qilingan yangi foydalanuvchi majburiy obunani o'tgach (yoki VIP bo'lsa darhol) hisoblanadi. Bonus: `REF_BONUS_DAYS` (standart 1 kun VIP) har haqiqiy taklif uchun; sozlamalardan o'zgaradi. Firibgarlikdan himoya: faqat yangi akkaunt, o'zini-o'zi taklif qilish yo'q, bir foydalanuvchi faqat bir marta hisoblanadi.

**Promo-kod turlari:** foizli chegirma, summali chegirma, bepul VIP kunlar. Maydonlar: kod, tur, qiymat, max ishlatish, amal qilish muddati, har foydalanuvchiga 1 marta, qaysi tariflar uchun.

### 1.9.1 Reklama moduli 📣
Reklama faqat **VIP bo'lmaganlarga** ko'rsatiladi (VIP "reklamasiz" imtiyozi).

**Joylashuv turlari:**
| Tur | Qachon chiqadi |
|---|---|
| 🎬 Kinodan keyin | Bepul foydalanuvchi kino/qismni olgach, ostidan reklama posti |
| 🏠 Menyuda | `/start` yoki bosh menyu ochilganda |
| ⏱ Rejali (broadcast) | Belgilangan vaqtda hammaga/segmentga (1.10 dagi Xabar yuborish bilan bog'liq) |
| 📌 Kino kartasida | Poster/ma'lumot xabari ostidagi sponsor tugmasi |

**Reklama posti:** istalgan xabar turi (matn, rasm, video, GIF) + `🔗 URL` tugmalari; admin botga yuboradi, bot saqlaydi (storage kanalga nusxa). uz/ru alohida yoki bitta post.

**Sozlamalar (har reklama uchun):**
- Holat: `▶️ Faol` / `⏸ To'xtatilgan` / `🏁 Tugagan`
- Boshlanish va tugash sanasi
- Maksimal ko'rsatish soni (limit tugasa avtomatik to'xtaydi)
- Chastota: har N-kinodan keyin / foydalanuvchiga kuniga ko'pi bilan M marta
- Auditoriya: til (uz/ru/hamma), yangi/eski foydalanuvchi
- Bir nechta faol reklama bo'lsa: navbat bilan aylantirib (rotation) yoki vazn (weight) bo'yicha

**Statistika:** ko'rsatilganlar soni, noyob foydalanuvchilar, bosishlar (CTR). Bosishni hisoblash uchun URL tugmalar `https://kino1.neonsoft.uz/r/...` orqali o'tadi (bot bilan bir konteynerdagi redirect, domen tayyor).

**Admin tugmalari:** `📣 Reklamalar` → `➕ Yangi reklama` · `📋 Ro'yxat` · `▶️ Yoqish` · `⏸ To'xtatish` · `✏️ Tahrirlash` · `🗑 O'chirish` · `📊 Statistika` · `👁 Ko'rib chiqish (preview)`

### 1.9.2 Ban va foydalanuvchi boshqaruvi 🚫
- `🚫 Ban` — sabab bilan, **doimiy yoki muddatli** (1 soat / 1 kun / 7 kun / 30 kun / maxsus). Muddat tugagach avtomatik ochiladi.
- Banlangan foydalanuvchi botdan foydalana olmaydi: har qanday xabarga "🚫 Siz bloklangansiz" (sabab va muddat bilan) javobi, boshqa funksiya ishlamaydi. Spam bo'lmasligi uchun javob 1 soatda 1 marta.
- Ban topish: ID, @username, yoki xabarni forward qilish orqali.
- `✅ Unban`, `📋 Banlar ro'yxati` (sahifalab, qidiruv), `🚫 Ommaviy ban` (ID ro'yxati yuborib).
- Admin va superuserlarni ban qilib bo'lmaydi.
- Foydalanuvchi kartasi: ID, username, til, qo'shilgan sana, oxirgi faollik, VIP holati, to'lovlar tarixi, takliflari, ko'rgan kinolari, ban holati. Tugmalar: `💎 VIP berish` · `🗑 VIP olish` · `🚫 Ban` · `✉️ Xabar yuborish` · `📜 Tarix`.
- Anti-spam: throttling (bir foydalanuvchidan soniyasiga N ta so'rov), takroriy buzuvchi avtomatik muddatli ban (sozlanadi).

### 1.9.3 Boshqaruv qo'shimchalari ⚙️
- 👮 **Adminlar:** superuser admin qo'shadi/o'chiradi (ID yoki forward orqali), har adminga ruxsatlar (kino, to'lov, broadcast, reklama, ban) alohida yoqiladi.
- 🧾 **Audit log:** kim, qachon, nima qildi (kino qo'shdi, to'lov tasdiqladi, ban berdi, VIP berdi, narx o'zgartirdi). Superuser ko'radi.
- 🛠 **Texnik rejim:** bot vaqtincha o'chirib qo'yish (foydalanuvchilarga xabar), adminlar kira oladi.
- 📤 **Eksport:** foydalanuvchilar, to'lovlar CSV ko'rinishida.
- 🔎 **Global qidiruv:** foydalanuvchi, to'lov (ID bo'yicha), kino (kod/nom bo'yicha) admin paneldan.
- 💾 **Backup tugmasi:** bazaning nusxasini hozir adminga yuborish.
- 🔔 **Xatolar:** bot xatosi, kanaldan chiqarilish, storage muammosi superuserga xabar bo'lib keladi.

### 1.10 Admin panel (bot ichida)
Rollar: **superuser** (`.env` dagi `SUPERUSER_IDS`, adminlarni qo'shadi/o'chiradi) va **admin** (DBda). Barcha tugmali (inline/reply).
- 🎬 Kino/serial: qo'shish (bosqichma-bosqich FSM), tahrirlash, o'chirish, fasl/qism qo'shish, til varianti qo'shish, qidirish
- 📢 Majburiy kanallar
- 💳 Kartalar (qo'shish/o'chirish/yoqish/o'chirish/tartib)
- 💎 Tariflar va narxlar
- 🧾 To'lovlar: kutilayotganlar, tarix
- 📣 Reklamalar (1.9.1)
- 🎟 Promo-kodlar, 🤝 Referal sozlamalari
- 📨 Broadcast: hamma / VIP / VIP emas / til bo'yicha; istalgan xabar turi (matn, rasm, video + tugma); tezlik ~20 xabar/s; progress va natija (yuborildi / bloklagan)
- 👤 Foydalanuvchilar: qidirish, karta, VIP berish/olish, ban/unban, xabar yuborish (1.9.2)
- 👮 Adminlar, 🧾 Audit log, 🛠 Texnik rejim, 📤 Eksport, 💾 Backup (1.9.3)
- 📊 Statistika: foydalanuvchilar (jami/kunlik), faol, bloklaganlar, VIP soni, daromad (kun/hafta/oy), top kinolar, manbalar (Instagram reels bo'yicha `start=ig_xxx`), referallar
- ⚙️ Sozlamalar: matnlar, reklama posti, ref bonus, eslatma vaqtlari

---

## 2. Arxitektura

```
kinoBot/
├── docker-compose.yml        # bot, postgres, redis
├── Dockerfile
├── .env.example
├── alembic/ , alembic.ini
├── pyproject.toml / requirements.txt
└── app/
    ├── main.py               # bot + dispatcher + scheduler start
    ├── config.py             # pydantic-settings (.env)
    ├── db/ (base.py, models/, session.py)
    ├── repositories/         # DB so'rovlari
    ├── services/             # subscription, vip, payment, movie, referral, promo, broadcast, stats
    ├── handlers/
    │   ├── user/ (start, movie, vip, profile, referral, language)
    │   └── admin/ (movies, channels, cards, plans, payments, promo, broadcast, users, stats, settings)
    ├── middlewares/          # db session, user loader/i18n, ban check, throttling, subscription
    ├── keyboards/
    ├── states/               # FSM
    ├── scheduler/            # reminders, vip expiry, minutely tick
    ├── locales/ (uz.py, ru.py)
    └── utils/
```

- **FSM:** Redis storage.
- **Webhook rejimi** (domen bor): bot `https://kino1.neonsoft.uz/webhook/<secret>` orqali update oladi (aiohttp web-server, Telegram `secret_token` bilan tekshiriladi). Lokal ishlab chiqishda polling.
- **Veb qism (bitta konteyner ichida):** `/webhook/...` (Telegram), `/r/<ad_id>/<user>` (reklama bosishini hisoblab yo'naltirish, CTR), `/health` (tekshiruv).

### 2.1 Deploy: serverda boshqa loyihalar bor
Server (DigitalOcean, Ubuntu) da boshqa Docker loyihalar ishlayapti, shuning uchun to'qnashuvlarsiz joylashtiramiz:
- Compose loyiha nomi alohida (`name: kinobot`), konteyner/tarmoq/volume nomlari `kinobot_*` prefiksli.
- **Postgres va Redis tashqariga ochilmaydi** (portsiz, faqat ichki tarmoqda).
- Bot veb-serveri faqat `127.0.0.1:${APP_PORT}` ga bog'lanadi (tashqaridan to'g'ridan-to'g'ri kirib bo'lmaydi). `APP_PORT` — serverda band bo'lmagan port (deploy oldidan `ss -tlnp` / `docker ps` bilan tekshiriladi, masalan 8095).
- **Domen:** `kino1.neonsoft.uz` → DNS A-yozuv server IP'ga. Serverdagi mavjud reverse proxy (nginx / Caddy / Traefik — qaysi biri borligiga qarab) `kino1.neonsoft.uz` ni `127.0.0.1:APP_PORT` ga yo'naltiradi, HTTPS (Let's Encrypt) bilan. Telegram webhook faqat HTTPS (443/8443) qabul qiladi.
- Mavjud loyihalarning konfiguratsiyasiga tegilmaydi; faqat yangi server-blok qo'shiladi.
- Yangilash: `git pull && docker compose up -d --build`, migratsiyalar avtomatik (`alembic upgrade head`).
- **Scheduler:** APScheduler, har daqiqada DB tekshiradi (holat DBda, restartga chidamli).
- **Broadcast:** alohida asyncio task, rate limit, `TelegramRetryAfter` / `ForbiddenError` ishlovi.
- **Backup:** kuniga `pg_dump` (compose'da alohida servis), arxiv adminga Telegram orqali yoki serverdagi volume'ga.
- **Xavfsizlik:** token va sozlamalar faqat `.env`da; throttling middleware; admin handlerlar rolni tekshiradi; to'lov holatlarida atomik yangilash.
- **Log:** structlog/logging; xatolar superuserga yuboriladi.

### `.env` namunasi
```
BOT_TOKEN=
SUPERUSER_IDS=123456,789012
DATABASE_URL=postgresql+asyncpg://kino:pass@db:5432/kino
REDIS_URL=redis://redis:6379/0
STORAGE_CHANNEL_IDS=-100...,-100...
PAYMENT_ADMIN_CHAT_ID=-100... # cheklar tushadigan admin guruhi (majburiy)
REF_BONUS_DAYS=1
WEBHOOK_BASE_URL=https://kino1.neonsoft.uz
WEBHOOK_SECRET=               # tasodifiy uzun qator
APP_PORT=8095                 # server'dagi bo'sh port, 127.0.0.1 ga bog'lanadi
BOT_MODE=webhook              # webhook | polling (lokal)
```

---

## 3. Ma'lumotlar bazasi

| Jadval | Asosiy maydonlar |
|---|---|
| `users` | tg_id, username, lang, vip_until, is_lifetime, is_blocked, is_banned, referrer_id, source, created_at, last_active |
| `admins` | tg_id, added_by, created_at |
| `movies` | id, code (unique), type (movie/series), title_uz/ru, desc_uz/ru, year, genres, poster_file_id, views, is_active, vip_only |
| `seasons` | movie_id, number |
| `episodes` | season_id, number, title, vip_only |
| `video_files` | movie_id / episode_id, lang, storage_chat_id, message_id, file_unique_id |
| `required_channels` | chat_id, title, kind (public/private/join_request), invite_link, is_active, sort |
| `join_requests` | user_id, chat_id, created_at |
| `plans` | name_uz/ru, days, is_lifetime, price, is_active, sort |
| `cards` | bank_name, number, holder, is_active, sort |
| `payments` | id, user_id, plan_id, amount, promo_id, status, receipt_file_id, reviewed_by, reject_reason, created_at, reviewed_at |
| `payment_reminders` | payment_id, step, sent_at |
| `promo_codes` | code, kind, value, max_uses, used_count, expires_at, plan_ids |
| `promo_uses` | promo_id, user_id, payment_id |
| `referrals` | referrer_id, referred_id, rewarded, created_at |
| `settings` | key, value (matnlar, ref bonus, reklama posti) |
| `view_logs` | user_id, movie_id, episode_id, created_at |
| `broadcasts` | id, by, segment, total, sent, failed, status |
| `ads` | id, title, content_chat_id, content_message_id, buttons (json), placement, lang, status, starts_at, ends_at, max_views, views, freq_every_n, freq_per_day, weight |
| `ad_views` | ad_id, user_id, created_at |
| `ad_clicks` | ad_id, user_id, created_at |
| `bans` | user_id, reason, banned_by, banned_at, expires_at (NULL = doimiy), is_active |
| `admin_permissions` | admin_id, permission (movies / payments / broadcast / ads / ban / ...) |
| `audit_log` | id, admin_id, action, target_type, target_id, details (json), created_at |

---

## 4. Ishlab chiqish tartibi (hammasi bitta loyiha, ketma-ket)

1. **Poydevor:** loyiha skeleti, Docker Compose, config, DB modellari + Alembic, middleware'lar, i18n (uz/ru), rollar.
2. **Kontent:** admin kino/serial qo'shish (storage, poster, til variantlari), kod bo'yicha yuborish, serial navigatsiyasi.
3. **Obuna:** majburiy kanallar (3 tur), tekshiruv, kutilayotgan kodni qaytarish, deep link (`m1234`).
4. **VIP va to'lov:** tariflar, kartalar, chek oqimi, admin tasdiqlashi, VIP muddati, `protect_content` mantiqi, reklama posti.
5. **Eslatmalar:** to'lovga undash, VIP tugash xabarlari, admin eslatmalari.
6. **Referal va promo-kod.**
7. **Boshqaruv:** reklama moduli, ban (doimiy/muddatli), foydalanuvchi kartasi, adminlar va ruxsatlar, audit log, broadcast, statistika, eksport, texnik rejim, sozlamalar.
8. **Production:** backup, logging, xatolar haqida xabar, serverga deploy ko'rsatmasi, test (asosiy servislar uchun pytest).

---

## 4.1 Tugmalar va matnlar (emoji bilan, uz/ru ikkala tilda)

Qoida: har bir tugma va muhim xabar emoji bilan boshlanadi; matnlar `locales/uz.py` va `ru.py` da, kodda qattiq yozilmaydi.

**Foydalanuvchi asosiy menyu (reply keyboard):**
`🎬 Kino qidirish` · `💎 VIP obuna` · `👤 Profilim` · `🤝 Do'stlarni taklif qilish` · `🎟 Promo-kod` · `🌐 Til` · `📞 Aloqa`

**Kino kodi so'ralganda:** "🔎 Kino kodini yuboring (masalan: 1234)"; topilmasa "😕 Bunday kod topilmadi, qayta urinib ko'ring"

**Majburiy obuna xabari:**
`💎 VIP sotib olish (obunasiz ko'rish)` ← eng tepada
`📢 Kanal 1` `📢 Kanal 2` ...
`✅ Obuna bo'ldim, tekshirish`

**Kino kartasi:** `🎬 Nom` · `📅 Yil` · `🎭 Janr` · `⏱ Davomiyligi` · `🌐 Til` · `👁 Ko'rishlar` · `📝 Tavsif`
Til tanlash: `🇺🇿 O'zbekcha` `🇷🇺 Русский`

**Serial:** `📺 1-fasl` `📺 2-fasl` → `▶️ 1-qism` `▶️ 2-qism` ... → `⏮ Oldingi` `⏭ Keyingi` `◀️` `▶️` `🔙 Orqaga`

**Faqat VIP kino:** "🔒 Bu kino faqat VIP obunachilar uchun 💎" → `💎 VIP sotib olish`

**VIP tariflari:**
`⚡ Kunlik — 3 000 so'm` · `📅 Haftalik — 15 000 so'm` · `🔥 Oylik — 39 000 so'm` · `🏆 Yillik — 299 000 so'm` · `👑 Umrbod — 499 000 so'm`
`🎟 Promo-kod kiritish` · `🔙 Orqaga`

**To'lov:** `💳 Humo` `💳 Uzcard` `💳 Uzum Bank` (karta raqami nusxalanadigan), `🧾 Chekni yuborish`, `❌ Bekor qilish`
Holatlar: `⏳ Tekshirilmoqda` · `✅ VIP faollashtirildi 🎉` · `❌ Rad etildi: sabab`

**Eslatma xabarlari:** "⏰ To'lovingizni yakunlang!" · "🎁 Bugun maxsus chegirma!" · "⚠️ VIP'ingiz 3 kundan keyin tugaydi" · "😢 VIP muddati tugadi, yangilang 💎"

**Profil:** `🆔 ID` · `💎 VIP holati` · `📆 Tugash sanasi` · `👥 Takliflar` · `🎁 Bonus kunlar`

**Admin panel (reply keyboard):**
`🎬 Kinolar` · `📢 Kanallar` · `💳 Kartalar` · `💎 Tariflar` · `🧾 To'lovlar` · `🎟 Promo-kodlar` · `🤝 Referal` · `📣 Reklamalar` · `📨 Xabar yuborish` · `👤 Foydalanuvchilar` · `🚫 Banlar` · `📊 Statistika` · `⚙️ Sozlamalar` · `👮 Adminlar` · `🧾 Audit log` · `🛠 Texnik rejim` · `📤 Eksport` (oxirgi to'rttasi faqat superuser)

**Kino qo'shish tugmalari:** `➕ Kino qo'shish` · `📺 Serial qo'shish` · `🖼 Poster` · `✏️ Tahrirlash` · `🗑 O'chirish` · `💎 Faqat VIP` · `🌐 Til varianti qo'shish` · `📂 Fasl qo'shish` · `➕ Qism qo'shish` · `✅ Saqlash` · `🚫 Bekor qilish`

**Cheklar guruhida:** `✅ Tasdiqlash` · `❌ Rad etish` → natija: "✅ Tasdiqlandi — @admin, 14:32"

---

## 5. Qabul qilingan qarorlar
- Qo'lda to'lov tasdiqlash (Click/Payme keyin, shart emas), bir nechta karta
- Faqat kod bilan qidiruv, Instagram reels uchun deep link va manba hisobi
- Uz + Rus; kino/serial til variantlari bazada
- Yopiq storage kanallar; barcha turdagi majburiy kanallar
- Bepul foydalanuvchida kunlik limit yo'q
- MVP bosqichi yo'q: to'liq tizim, Dockerda

## 6. Xavflar
- Storage kanal bloklansa, kontent yo'qoladi → bir nechta storage kanal va `file_unique_id` orqali zaxira nusxa.
- Telegram mualliflik huquqi shikoyatlari bo'yicha kanal va botni cheklashi mumkin; shuning uchun zaxira kanallar va admin buyruqlari bilan storage'ni tez almashtirish imkoniyati rejalashtirilgan.
