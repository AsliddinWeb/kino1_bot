#!/bin/sh
# Watchdog: bot javob bermay qolsa yoki Telegram webhook xato bersa — superuserga Telegramda xabar.
# Xabar Telegram API ga to'g'ridan-to'g'ri (curl) yuboriladi, shuning uchun bot o'chiq bo'lsa ham keladi.
#
# Muhit o'zgaruvchilari (.env dan):
#   BOT_TOKEN, SUPERUSER_IDS             — majburiy (xabar kimga ketishi)
#   WATCHDOG_CHAT_ID                     — bo'lmasa SUPERUSER_IDS dagi birinchi ID
#   WATCHDOG_URL=http://bot:8080/health  — tekshiriladigan manzil
#   WATCHDOG_INTERVAL=60                 — necha soniyada bir tekshirish
#   WATCHDOG_FAILS=3                     — ketma-ket nechta xatodan keyin "ishlamayapti" deyiladi
#   WATCHDOG_WEBHOOK_EVERY=10            — har nechta tekshiruvda bir webhook holati ko'riladi
#   WATCHDOG_DRY=1                       — xabar yubormasdan logga yozish (sinov uchun)
set -u

URL="${WATCHDOG_URL:-http://bot:8080/health}"
INTERVAL="${WATCHDOG_INTERVAL:-60}"
FAILS_LIMIT="${WATCHDOG_FAILS:-3}"
WEBHOOK_EVERY="${WATCHDOG_WEBHOOK_EVERY:-10}"
CHAT="${WATCHDOG_CHAT_ID:-$(echo "${SUPERUSER_IDS:-}" | cut -d, -f1 | tr -d ' ')}"

log() { echo "$(date '+%F %T') [watchdog] $*"; }

notify() {
  if [ "${WATCHDOG_DRY:-0}" = "1" ] || [ -z "${BOT_TOKEN:-}" ] || [ -z "$CHAT" ]; then
    log "XABAR: $1"
    return 0
  fi
  curl -s -m 20 -o /dev/null "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
    --form-string "chat_id=$CHAT" --form-string "text=$1" || log "Telegramga xabar yuborib bo'lmadi"
}

check_webhook() {
  [ -n "${BOT_TOKEN:-}" ] || return 0
  info=$(curl -s -m 20 "https://api.telegram.org/bot${BOT_TOKEN}/getWebhookInfo") || return 0
  last_error=$(echo "$info" | jq -r '.result.last_error_date // 0' 2>/dev/null || echo 0)
  pending=$(echo "$info" | jq -r '.result.pending_update_count // 0' 2>/dev/null || echo 0)
  now=$(date +%s)
  # So'nggi 10 daqiqada xato bo'lgan va yetkazilmagan update'lar navbatda turgan bo'lsa
  if [ "$last_error" -gt 0 ] && [ $((now - last_error)) -lt 600 ] && [ "$pending" -gt 0 ]; then
    if [ "$webhook_alerted" = "0" ]; then
      message=$(echo "$info" | jq -r '.result.last_error_message // "?"')
      notify "⚠️ Telegram webhook xatosi: $message. Navbatda $pending ta yetkazilmagan xabar. nginx va sertifikatni tekshiring: curl https://kino1.neonsoft.uz/health"
      webhook_alerted=1
    fi
  elif [ "$webhook_alerted" = "1" ]; then
    notify "✅ Webhook yana ishlayapti."
    webhook_alerted=0
  fi
}

state=ok
fails=0
down_since=0
webhook_alerted=0
tick=0
log "Kuzatuv boshlandi: $URL har ${INTERVAL}s, ${FAILS_LIMIT} ta ketma-ket xatodan keyin ogohlantirish"

while true; do
  if curl -fsS -m 10 -o /dev/null "$URL" 2>/dev/null; then
    if [ "$state" = "down" ]; then
      minutes=$(( ($(date +%s) - down_since) / 60 ))
      notify "✅ Bot yana ishlayapti (taxminan $minutes daqiqa ishlamadi)."
      log "tiklandi"
    fi
    state=ok
    fails=0
  else
    fails=$((fails + 1))
    log "tekshiruv muvaffaqiyatsiz ($fails/$FAILS_LIMIT)"
    if [ "$fails" -ge "$FAILS_LIMIT" ] && [ "$state" = "ok" ]; then
      state=down
      down_since=$(date +%s)
      notify "🚨 KinoBot javob bermayapti! ($URL, ketma-ket $fails marta). Serverda: cd /home/projects/kino1_bot && docker compose ps && docker compose logs --tail 50 bot"
    fi
  fi
  tick=$((tick + 1))
  if [ $((tick % WEBHOOK_EVERY)) -eq 0 ]; then
    check_webhook
  fi
  sleep "$INTERVAL"
done
