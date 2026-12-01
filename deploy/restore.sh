#!/usr/bin/env bash
# Bazani zaxira nusxadan tiklash.
#   ./deploy/restore.sh backups/kino_20261202_040000.sql.gz
# DIQQAT: hozirgi baza ma'lumotlari o'chiriladi va nusxadagisi bilan almashtiriladi.
set -euo pipefail
cd "$(dirname "$0")/.."

FILE="${1:-}"
if [[ -z "$FILE" || ! -f "$FILE" ]]; then
  echo "Foydalanish: ./deploy/restore.sh backups/kino_YYYYMMDD_HHMMSS.sql.gz"
  echo "Mavjud nusxalar:"; ls -1t backups/kino_*.sql.gz 2>/dev/null | head -n 10 || echo "  (yo'q)"
  exit 1
fi
gzip -t "$FILE" || { echo "❌ Fayl buzilgan (gzip tekshiruvidan o'tmadi)"; exit 1; }

set -a; source .env; set +a
echo "⚠️  '$POSTGRES_DB' bazasi '$FILE' dagi nusxa bilan ALMASHTIRILADI."
read -r -p "Davom etish uchun 'ha' deb yozing: " answer
[[ "$answer" == "ha" ]] || { echo "Bekor qilindi."; exit 1; }

echo "→ Bot to'xtatilmoqda…"
docker compose stop bot
echo "→ Tiklanmoqda…"
gunzip -c "$FILE" | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" > /dev/null
echo "→ Bot ishga tushirilmoqda…"
docker compose start bot
echo "✅ Tiklandi. Tekshirish: docker compose logs --tail 30 bot"
