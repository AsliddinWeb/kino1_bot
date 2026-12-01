#!/usr/bin/env bash
# Serverga joylashdan OLDIN tekshiruv: docker, .env, bo'sh port, DNS, nginx, disk.
#   ./deploy/preflight.sh            — hammasini tekshiradi
#   SKIP_DNS=1 ./deploy/preflight.sh — DNS tekshiruvini o'tkazib yuboradi (internet kerak emas)
cd "$(dirname "$0")/.."

FAIL=0; WARN=0
ok()   { echo "✅ $*"; }
warn() { echo "⚠️  $*"; WARN=1; }
fail() { echo "❌ $*"; FAIL=1; }

port_busy() {  # 0 = band
  if command -v ss >/dev/null 2>&1; then ss -ltn 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$1\$"
  elif command -v lsof >/dev/null 2>&1; then lsof -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
  else return 1; fi
}

echo "── Docker"
command -v docker >/dev/null 2>&1 && ok "docker: $(docker --version | cut -d, -f1)" || fail "docker o'rnatilmagan"
docker compose version >/dev/null 2>&1 && ok "docker compose mavjud" || fail "docker compose (v2) topilmadi"

echo "── .env"
if [[ ! -f .env ]]; then
  fail ".env topilmadi. Yarating: cp .env.example .env  (so'ng to'ldiring)"
else
  set -a; source .env; set +a
  [[ -n "${BOT_TOKEN:-}" ]] && ok "BOT_TOKEN berilgan" || fail "BOT_TOKEN bo'sh"
  [[ "${BOT_TOKEN:-}" =~ ^[0-9]{5,}:[A-Za-z0-9_-]{20,}$ ]] || fail "BOT_TOKEN ko'rinishi noto'g'ri (@BotFather bergan token kerak)"
  [[ "${SUPERUSER_IDS:-}" =~ [0-9]{5,} ]] && ok "SUPERUSER_IDS: ${SUPERUSER_IDS}" || fail "SUPERUSER_IDS bo'sh yoki noto'g'ri"
  if [[ -z "${POSTGRES_PASSWORD:-}" || "${POSTGRES_PASSWORD}" == "change-me" || "${POSTGRES_PASSWORD}" == "localtestpass" ]]; then
    fail "POSTGRES_PASSWORD standart/bo'sh. Yangisi: openssl rand -hex 16"
  else ok "POSTGRES_PASSWORD o'zgartirilgan"; fi
  if [[ "${BOT_MODE:-polling}" == "webhook" ]]; then
    ok "BOT_MODE=webhook"
    [[ "${WEBHOOK_BASE_URL:-}" == https://* ]] && ok "WEBHOOK_BASE_URL: ${WEBHOOK_BASE_URL}" || fail "WEBHOOK_BASE_URL https:// bilan boshlanishi kerak"
    [[ "${WEBHOOK_SECRET:-}" =~ ^[A-Za-z0-9_-]{16,}$ ]] && ok "WEBHOOK_SECRET yetarli uzunlikda" || fail "WEBHOOK_SECRET kamida 16 belgi (lotin harf/raqam/_-). Yangisi: openssl rand -hex 24"
  else
    warn "BOT_MODE=${BOT_MODE:-polling} — serverda 'webhook' bo'lishi kerak"
  fi
  [[ -n "${STORAGE_CHANNEL_IDS:-}" ]] && ok "STORAGE_CHANNEL_IDS berilgan (boshlang'ich ro'yxat)" || warn "STORAGE_CHANNEL_IDS bo'sh — kanalni ishga tushgach admin paneldan qo'shing (🎬 Kinolar → 🗄 Storage kanallar)"
  [[ -n "${PAYMENT_ADMIN_CHAT_ID:-}" ]] && ok "PAYMENT_ADMIN_CHAT_ID berilgan" || ok "PAYMENT_ADMIN_CHAT_ID bo'sh — cheklar guruhini botni guruhga qo'shib tanlaysiz"
  [[ "$(stat -c %a .env 2>/dev/null || stat -f %Lp .env)" =~ ^(600|400)$ ]] && ok ".env ruxsati yopiq" || warn ".env hamma o'qiy oladi. Yoping: chmod 600 .env"
fi

echo "── Port"
PORT="${APP_PORT:-8095}"
if docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep -q "^kinobot_app .*:${PORT}->"; then
  ok "port ${PORT} — shu loyihaning o'zi band qilgan (yangilash)"
elif port_busy "$PORT"; then
  fail "port ${PORT} BAND. Boshqa loyiha ishlatyapti. Bo'sh port: $(for p in $(seq 8095 8200); do port_busy "$p" || { echo $p; break; }; done) (APP_PORT ni .env da almashtiring)"
else
  ok "port ${PORT} bo'sh (faqat 127.0.0.1 ga bog'lanadi)"
fi

echo "── Domen"
DOMAIN="$(echo "${WEBHOOK_BASE_URL:-}" | sed -E 's#https?://##; s#/.*##')"
if [[ -z "$DOMAIN" ]]; then warn "domen aniqlanmadi (WEBHOOK_BASE_URL)"
elif [[ "${SKIP_DNS:-0}" == "1" ]]; then warn "DNS tekshiruvi o'tkazib yuborildi"
else
  for host in "$DOMAIN" "www.$DOMAIN"; do
    resolved="$(getent hosts "$host" 2>/dev/null | awk '{print $1}' | head -n1 || true)"
    [[ -z "$resolved" ]] && resolved="$(dig +short "$host" 2>/dev/null | tail -n1 || true)"
    myip="$(curl -s -m 5 https://api.ipify.org || true)"
    if [[ -z "$resolved" ]]; then fail "$host DNS da topilmadi"
    elif [[ -n "$myip" && "$resolved" != "$myip" ]]; then fail "$host → $resolved, lekin bu server IP si $myip"
    else ok "$host → $resolved${myip:+ (server IP bilan mos)}"; fi
  done
fi

echo "── nginx va disk"
command -v nginx >/dev/null 2>&1 && ok "nginx o'rnatilgan" || warn "nginx topilmadi (shu foydalanuvchi PATH ida). Server ichida: which nginx"
command -v certbot >/dev/null 2>&1 && ok "certbot o'rnatilgan" || warn "certbot topilmadi: sudo apt install certbot"
free_gb=$(df -Pk . | awk 'NR==2 {printf "%d", $4/1024/1024}')
[[ "$free_gb" -ge 3 ]] && ok "bo'sh disk: ${free_gb} GB" || warn "bo'sh disk kam: ${free_gb} GB"

echo
if [[ $FAIL -eq 1 ]]; then echo "❌ Xatolar bor — avval ularni tuzating."; exit 1
elif [[ $WARN -eq 1 ]]; then echo "⚠️  Ogohlantirishlar bor, lekin davom etish mumkin."
else echo "🎉 Hammasi tayyor!"; fi
