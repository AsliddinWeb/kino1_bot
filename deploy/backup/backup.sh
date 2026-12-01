#!/bin/sh
# Bazaning kunlik zaxira nusxasi: pg_dump → gzip → ./backups, eskilarini o'chirish, Telegramga yuborish.
#
# Muhit o'zgaruvchilari (.env dan):
#   POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB   — majburiy
#   BACKUP_HOUR=4          — qaysi soatda (konteyner vaqt zonasi bo'yicha, TIMEZONE)
#   BACKUP_KEEP_DAYS=14    — necha kunlik nusxa saqlanadi
#   BACKUP_UPLOAD=1        — 1: nusxani Telegramga yuborish (BOT_TOKEN va chat kerak), 0: yuborma
#   BACKUP_CHAT_ID         — yuboriladigan chat (bo'lmasa SUPERUSER_IDS dagi birinchi ID)
#   BACKUP_ON_START=1      — ishga tushganda oxirgi ~20 soatda nusxa bo'lmasa, darhol bitta olish
#   BACKUP_ONCE=1          — bitta nusxa olib chiqib ketish (sinov uchun)
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR:-4}"
DB_HOST="${POSTGRES_HOST:-db}"
CHAT="${BACKUP_CHAT_ID:-$(echo "${SUPERUSER_IDS:-}" | cut -d, -f1 | tr -d ' ')}"
MAX_UPLOAD_BYTES=$((49 * 1024 * 1024))   # Telegram bot fayl limiti ~50 MB
export PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD berilmagan}"

mkdir -p "$BACKUP_DIR"
log() { echo "$(date '+%F %T') [backup] $*"; }

can_upload() {
  [ "${BACKUP_UPLOAD:-1}" = "1" ] && [ -n "${BOT_TOKEN:-}" ] && [ -n "$CHAT" ]
}

tg_message() {
  can_upload || return 0
  curl -s -m 30 -o /dev/null "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
    --form-string "chat_id=$CHAT" --form-string "text=$1" || true
}

tg_document() {  # $1 = fayl, $2 = izoh
  can_upload || return 0
  response=$(curl -s -m 180 "https://api.telegram.org/bot${BOT_TOKEN}/sendDocument" \
    --form-string "chat_id=$CHAT" --form-string "caption=$2" -F "document=@$1" || true)
  case "$response" in
    *'"ok":true'*) log "Telegramga yuborildi (chat $CHAT)" ;;
    *) log "Telegramga yuborib bo'lmadi (fayl serverda saqlangan)" ;;
  esac
}

prune() {
  deleted=$(find "$BACKUP_DIR" -name 'kino_*.sql.gz' -mtime +"$KEEP_DAYS" -print -delete | wc -l)
  [ "$deleted" -gt 0 ] && log "Eskirgan nusxalar o'chirildi: $deleted ta (>${KEEP_DAYS} kun)" || true
}

do_backup() {
  ts=$(date +%Y%m%d_%H%M%S)
  file="$BACKUP_DIR/kino_${ts}.sql.gz"
  sql="$BACKUP_DIR/.kino_${ts}.sql.part"

  if pg_dump -h "$DB_HOST" -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --clean --if-exists > "$sql" \
     && [ -s "$sql" ] && gzip -9 "$sql" && gzip -t "$sql.gz"; then
    mv "$sql.gz" "$file"
    size=$(wc -c < "$file")
    log "OK: $file ($size bayt)"
    prune
    if [ "$size" -le "$MAX_UPLOAD_BYTES" ]; then
      tg_document "$file" "💾 Baza zaxira nusxasi $(date '+%d.%m.%Y %H:%M')"
    else
      log "Fayl Telegram limitidan katta — faqat serverda saqlandi"
      tg_message "💾 Zaxira nusxa olindi, lekin Telegramga sig'maydi ($size bayt). Serverdagi backups/ papkasida."
    fi
  else
    rm -f "$sql" "$sql.gz"
    log "XATO: backup olinmadi"
    tg_message "🚨 Baza zaxira nusxasini olib bo'lmadi! Server loglarini tekshiring: docker logs kinobot_backup"
    return 1
  fi
}

if [ "${BACKUP_ONCE:-0}" = "1" ]; then
  do_backup
  exit $?
fi

if [ "${BACKUP_ON_START:-1}" = "1" ]; then
  recent=$(find "$BACKUP_DIR" -name 'kino_*.sql.gz' -mmin -1200 | head -n 1)
  if [ -z "$recent" ]; then
    log "Oxirgi 20 soatda nusxa yo'q — hozir olinadi"
    do_backup || true
  fi
fi

log "Kunlik backup rejalashtirildi: har kuni soat ${HOUR}:00 (${TZ:-UTC}), ${KEEP_DAYS} kun saqlanadi"
while true; do
  now=$(date +%s)
  next=$(date -d "$(date +%F) $(printf '%02d' "$HOUR"):00:00" +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  do_backup || true
done
