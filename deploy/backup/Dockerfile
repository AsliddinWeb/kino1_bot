FROM postgres:16-alpine

# pg_dump postgres rasmida bor; curl (Telegramga yuborish), jq (JSON), tzdata (vaqt zonasi) qo'shamiz.
# Shu rasm ikki xizmat uchun: backup (standart) va watchdog (docker-compose'da entrypoint o'zgartiriladi).
RUN apk add --no-cache curl jq tzdata

COPY backup.sh watchdog.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/backup.sh /usr/local/bin/watchdog.sh

ENTRYPOINT ["/usr/local/bin/backup.sh"]
