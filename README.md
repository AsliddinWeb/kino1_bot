# 🎬 KinoBot

Telegram kino bot: kino kodi bo'yicha yuborish, majburiy obuna, VIP (karta orqali qo'lda tasdiqlash),
serial, reklama, referal, promo-kod, broadcast, statistika va admin panel.

**Texnologiya:** Python 3.12 · aiogram 3 · PostgreSQL · Redis · Docker Compose · nginx (webhook).
Rejaning to'liq tavsifi: [PLAN.md](PLAN.md).

---

## 1. Serverga joylash (birinchi marta)

Server: Ubuntu, Docker va nginx o'rnatilgan, boshqa loyihalar ham ishlab turibdi.
Bu loyiha ularga tegmaydi: faqat `kinobot_*` nomli konteynerlar va `kino1.neonsoft.uz` uchun alohida nginx fayli qo'shiladi.

### 1.1. Loyihani serverga yuklab oling

```bash
cd /home/projects
git clone https://github.com/AsliddinWeb/kino1_bot.git
cd kino1_bot
```

### 1.2. Telegramda tayyorlang

1. **Bot yarating:** @BotFather → `/newbot` → token oling.
2. **O'z ID ingiz:** @userinfobot ga `/start` yozing → raqamni oling (superuser ID).
3. **Storage kanal(lar):** yangi **yopiq** kanal oching → botni **admin** qiling (xabar yuborish huquqi bilan).
   Kanallar istalgancha bo'lishi mumkin: ularni keyin admin paneldan qo'shasiz (**🎬 Kinolar → 🗄 Storage kanallar**).
   Bot kanalga admin bo'lishi bilan sizga «storage sifatida qo'shaymi?» deb o'zi yozadi.
4. **Cheklar guruhi:** yangi (yopiq bo'lishi mumkin) guruh oching → botni qo'shing → chek tasdiqlaydigan adminlarni qo'shing.
   Bot sizga «Cheklar shu guruhga tushsinmi?» deb yozadi — **✅ Cheklar guruhi qilish** ni bosing. ID kerak emas.
   Bot guruhda allaqachon bo'lsa: guruhga **`/cheklar`** yozing (yoki `/` menyusidan tanlang) — shu guruh cheklar guruhi bo'ladi
   (faqat superuser yoki «To'lovlar» ruxsatli admin; boshqalarga bot javob bermaydi).
   Guruh ochilmasa, cheklar superuserning shaxsiy chatiga tushadi.
5. **ID lar:** kanal/guruhdan istalgan xabarni @userinfobot ga forward qiling yoki @getidsbot dan foydalaning.
   Kanal/guruh ID si `-100` bilan boshlanadi.

### 1.3. `.env` ni to'ldiring

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

Majburiy maydonlar: `BOT_TOKEN`, `SUPERUSER_IDS`, `WEBHOOK_SECRET`, `POSTGRES_PASSWORD`.
`PAYMENT_ADMIN_CHAT_ID` ixtiyoriy (cheklar guruhini botni guruhga qo'shib tanlaysiz).
`STORAGE_CHANNEL_IDS` ixtiyoriy (boshlang'ich ro'yxat, keyin kanallar admin paneldan boshqariladi). Maxfiy qiymatlarni shunday yarating:

```bash
openssl rand -hex 24   # WEBHOOK_SECRET uchun
openssl rand -hex 16   # POSTGRES_PASSWORD uchun
```

**Bo'sh port tanlash.** Serverda boshqa loyihalar bor, shuning uchun `APP_PORT` band bo'lmasligi kerak:

```bash
ss -ltn | grep 8095    # hech narsa chiqmasa — port bo'sh
```

Band bo'lsa, `.env` da `APP_PORT` ni o'zgartiring (masalan 8096).

### 1.4. Preflight tekshiruv

```bash
./deploy/preflight.sh
```

Docker, `.env`, port, DNS (domen shu serverga qaraydimi), nginx va diskni tekshiradi. `❌` bo'lsa, avval tuzating.

### 1.5. nginx va HTTPS (botdan OLDIN)

Sertifikat botga bog'liq emas, shuning uchun bot ishga tushishidan oldin olinadi.
DNS da `kino1.neonsoft.uz` va `www.kino1.neonsoft.uz` shu server IP siga qarashi kerak (siz sozlab qo'ygansiz).

**1-qadam: vaqtincha HTTP sozlama + sertifikat olish**

```bash
sudo mkdir -p /var/www/certbot
sudo cp deploy/nginx/01-http.conf /etc/nginx/sites-available/kino1.neonsoft.uz
sudo ln -sf /etc/nginx/sites-available/kino1.neonsoft.uz /etc/nginx/sites-enabled/kino1.neonsoft.uz
sudo nginx -t && sudo systemctl reload nginx

sudo certbot certonly --webroot -w /var/www/certbot \
  -d kino1.neonsoft.uz -d www.kino1.neonsoft.uz
```

**2-qadam: yakuniy HTTPS sozlama**

`APP_PORT` ni `.env` dagi bilan almashtirib o'rnating (masalan 8095):

```bash
sudo sed "s/__APP_PORT__/8095/" deploy/nginx/02-https.conf \
  | sudo tee /etc/nginx/sites-available/kino1.neonsoft.uz > /dev/null
sudo nginx -t && sudo systemctl reload nginx
```

Sertifikatni yangilash avtomatik (certbot taymeri). Tekshirish: `sudo certbot renew --dry-run`.

### 1.6. Botni ishga tushiring

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f bot
```

Logda `Veb-server 8080 portda ishga tushdi` va `Webhook o'rnatildi` chiqishi kerak.
Baza migratsiyalari avtomatik bajariladi. Webhook o'rnatilmasa (Telegram vaqtincha javob bermasa),
bot bir necha marta qayta urinadi.

### 1.7. Tekshiring

```bash
curl -s https://kino1.neonsoft.uz/health          # {"status": "ok"}
curl -sI https://www.kino1.neonsoft.uz | head -n 3  # 301 → https://kino1.neonsoft.uz
curl -s "https://api.telegram.org/bot<TOKEN>/getWebhookInfo"   # url to'g'ri, last_error_message yo'q
```

Keyin Telegramda botga `/start` yozing. Superuser sifatida `/admin` ni oching.

### 1.8. Birinchi sozlash (admin panelda)

1. **💳 Kartalar** — to'lov kartalarini qo'shing (Humo, Uzcard, Uzum...).
2. **💎 Tariflar** — standart 5 ta tarif yaratilgan, narxlarni o'zingizga moslang.
3. **📢 Kanallar** — majburiy obuna kanallarini qo'shing (bot ularda admin bo'lishi kerak).
4. **🗄 Storage kanallar** (🎬 Kinolar ichida) — videolar saqlanadigan kanal(lar)ni qo'shing, asosiy kanalni tanlang.
   Asosiy kanal ishlamay qolsa, bot boshqa faol kanalga o'tadi. `🧪 Tekshirish` bot kanalda ishlay oladimi ko'rsatadi.
5. **🎬 Kinolar** — kino/serial qo'shing. Katta videoni storage kanalga o'zingiz yuklab, postni botga forward qiling
   (qaysi storage kanaldan bo'lsa ham, qayta ko'chirilmaydi — o'sha postga bog'lanadi).
   Ixtiyoriy: bitta kinoning bir nechta sifatini (360p–2160p) ketma-ket yuboring, sifatni bot o'zi aniqlaydi.
   Keyin qo'shish yoki tuzatish: kino kartasi → **🎞 Videolar (til, sifat)**.
6. **🛠 Bot sozlamalari** — aloqa `@username`, salomlashuv matni, eslatma vaqtlari.
7. **👮 Adminlar** — kerak bo'lsa yordamchi adminlar va ruxsatlar.

---

## 2. Kundalik ishlar

| Nima qilish kerak | Buyruq |
|---|---|
| Yangi versiyani joylash | `git pull && docker compose up -d --build` |
| Loglarni ko'rish | `docker compose logs -f --tail 100 bot` |
| Holat | `docker compose ps` |
| Qayta ishga tushirish | `docker compose restart bot` |
| To'xtatish | `docker compose down` (ma'lumotlar saqlanadi) |
| Baza ichiga kirish | `docker compose exec db psql -U kino -d kino` |

> ⚠️ `docker compose down -v` **ma'lumotlarni o'chiradi** (`-v` volume larni ham yo'q qiladi). Ishlatmang.

### Zaxira nusxa (backup)

`backup` xizmati har kuni soat `BACKUP_HOUR` da bazani `./backups/kino_YYYYMMDD_HHMMSS.sql.gz` ga saqlaydi,
`BACKUP_KEEP_DAYS` kundan eskilarini o'chiradi va nusxani Telegramda superuserga yuboradi (50 MB gacha).
Xizmat ishga tushganda oxirgi 20 soatda nusxa bo'lmasa, darhol bittasini oladi.

```bash
docker compose logs --tail 20 backup                 # backup holati
docker compose run --rm -e BACKUP_ONCE=1 backup      # hoziroq nusxa olish
ls -lh backups/
```

**Tiklash:**

```bash
./deploy/restore.sh backups/kino_20261202_040000.sql.gz
```

Skript tasdiq so'raydi, botni to'xtatadi, bazani tiklaydi va botni qayta ishga tushiradi.
Muhim: nusxalarni vaqti-vaqti bilan boshqa joyga ham ko'chirib qo'ying (Telegramga tushganlari ham shu uchun).

### Kuzatuv (watchdog)

`watchdog` xizmati har daqiqada botning `/health` manzilini tekshiradi. Ketma-ket 3 marta javob bo'lmasa,
superuserga Telegramda **"🚨 KinoBot javob bermayapti"** xabari keladi, tiklanganda **"✅ yana ishlayapti"**.
Har 10 daqiqada Telegram webhook xatolarini ham tekshiradi (masalan sertifikat muddati o'tsa).
Xabar Telegram API ga to'g'ridan-to'g'ri yuboriladi, shuning uchun bot o'chiq bo'lsa ham keladi.

```bash
docker compose logs --tail 20 watchdog
```

> Butun server o'chsa watchdog ham o'chadi. Buni ham bilish uchun tashqi bepul xizmat (masalan UptimeRobot)
> ga `https://kino1.neonsoft.uz/health` ni qo'shish mumkin — ixtiyoriy.

### Eski statistika yozuvlari

Har kuni kino ko'rishlar va reklama ko'rsatish/bosish yozuvlarining eskilari o'chiriladi (standart 180 kun,
**🛠 Bot sozlamalari → 🧹 Statistika yozuvlari**). Kinoning umumiy ko'rishlar soni va reklama hisoblagichi saqlanadi.

### Portni almashtirish

1. `.env` da `APP_PORT` ni o'zgartiring.
2. nginx faylidagi portni ham o'zgartiring (1.5, 2-qadam) va `sudo systemctl reload nginx`.
3. `docker compose up -d`.

---

## 3. Muammolar

| Alomat | Sabab / yechim |
|---|---|
| Bot javob bermayapti | `docker compose logs bot` — xato bormi? `getWebhookInfo` da `last_error_message` ni o'qing |
| `getWebhookInfo`: `Wrong response from the webhook: 502` | Bot konteyneri ishlamayapti yoki nginx dagi port `APP_PORT` bilan mos emas |
| `getWebhookInfo`: `SSL error` | Sertifikat olinmagan/yaroqsiz: `sudo certbot certificates` |
| Konteyner `Sozlama xatosi: ...` bilan to'xtaydi | `.env` ni tuzating (xato matni nimani yetishmasligini aytadi), `docker compose up -d` |
| `bind: address already in use` | `APP_PORT` band: boshqa port tanlang (1.3) |
| Kino kelmayapti, "video mavjud emas" | Bot storage kanalda admin emas yoki video kanaldan o'chib ketgan: «🗄 Storage kanallar» → 🧪 Tekshirish |
| Video qo'shganda "Storage kanal qo'shilmagan" | «🎬 Kinolar → 🗄 Storage kanallar» da kanal qo'shing |
| Majburiy kanal "tekshirib bo'lmadi" xabari | Bot o'sha kanalda admin emas; superuserga xabar keladi, kanal vaqtincha talab qilinmaydi |
| Reklama bosishlari 0 | `WEBHOOK_BASE_URL` berilmagan yoki nginx `/r/` yo'lini o'tkazmayapti |
| Cheklar guruhga tushmayapti | Botni guruhdan chiqarib qayta qo'shing — taklif keladi; yoki «🛠 Bot sozlamalari → 🧾 Cheklar guruhi». Guruhda a'zolar yoza olmasa, botni admin qiling |

Kutilmagan xatolar superuserga Telegramda avtomatik yuboriladi (bir xil xato 10 daqiqada bir marta).

---

## 4. Xavfsizlik

- `.env` faylini hech kimga bermang va git ga qo'shmang (`.gitignore` da bor). Token sizib chiqsa — @BotFather → `/revoke`.
- Postgres va Redis tashqariga ochilmagan. Bot porti faqat `127.0.0.1` da; tashqaridan faqat nginx (80/443) orqali.
- Firewall: faqat 22, 80, 443 ochiq bo'lsin (`sudo ufw status`).
- Webhook manzili va Telegram `secret_token` bilan himoyalangan; nginx webhook yo'liga faqat POST ruxsat beradi.
- Konteyner root bo'lmagan foydalanuvchi bilan ishlaydi.

---

## 5. Testlar

Testlar Docker ichida, soxta Telegram bilan ishlaydi (haqiqiy token kerak emas):

```bash
docker compose up -d db redis
docker compose run --rm --no-deps bot alembic upgrade head
for t in smoke smoke_movies smoke_channels smoke_vip smoke_reminders smoke_promo smoke_admin smoke_ops smoke_errors smoke_config smoke_storage smoke_menu; do
  docker compose run --rm --no-deps \
    -e STORAGE_CHANNEL_IDS=-1001234567890 -e PAYMENT_ADMIN_CHAT_ID=-1009990000001 -e THROTTLE_LIMIT=1000 \
    -e WEBHOOK_BASE_URL=https://kino1.neonsoft.uz -e WEBHOOK_SECRET=testsecret \
    -v "$PWD/tests:/app/tests" bot python -m tests.$t | tail -1
done
docker compose run --rm --no-deps -e THROTTLE_LIMIT=1000 -v "$PWD/tests:/app/tests" bot python -m tests.smoke_paygroup | tail -1
for t in smoke_spam smoke_robust; do
  docker compose run --rm --no-deps -e THROTTLE_LIMIT=3 -v "$PWD/tests:/app/tests" bot python -m tests.$t | tail -1
done
```

> Testlar bazadagi ma'lumotlarni tozalaydi — **ishlayotgan (production) bazada ishga tushirmang.**
>
> Soxta Telegram har bir yuborilgan xabarni Telegram kabi tekshiradi (HTML teglari, `<` `&` belgilari, 1024/4096 limit).
> Xato bo'lsa test `❌ HTML XATO` bilan yiqiladi.

## 6. Tuzilma

```
app/
  handlers/{user,admin}/   foydalanuvchi va admin bo'limlari
  services/                biznes mantiq (kino, VIP, to'lov, reklama, broadcast, statistika...)
  middlewares/             DB sessiya, foydalanuvchi/ban, tezlik cheklovi
  scheduler/               eslatmalar (to'lov, VIP tugashi, adminlar)
  locales/                 uz/ru matnlar
  db/models/               jadvallar (Alembic migratsiyalari: alembic/versions)
deploy/                    nginx sozlamalari, backup, restore, preflight
tests/                     smoke testlar
```
