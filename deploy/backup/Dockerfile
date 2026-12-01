FROM postgres:16-alpine

# pg_dump postgres rasmida bor; curl (Telegramga yuborish) va tzdata (vaqt zonasi) qo'shamiz
RUN apk add --no-cache curl tzdata

COPY backup.sh /usr/local/bin/backup.sh
RUN chmod +x /usr/local/bin/backup.sh

ENTRYPOINT ["/usr/local/bin/backup.sh"]
