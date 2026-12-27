#!/bin/sh
set -eu
if [ "${RENEWED_LINEAGE:-}" != /etc/letsencrypt/live/voice.snakesgo.com ]; then
  exit 0
fi
install -m 0640 -o root -g 65532 "$RENEWED_LINEAGE/fullchain.pem" /etc/snickz/voice/certs/fullchain.pem
install -m 0640 -o root -g 65532 "$RENEWED_LINEAGE/privkey.pem" /etc/snickz/voice/certs/privkey.pem
docker compose -f /etc/snickz/voice/compose.yml restart turn
nginx -t
systemctl reload nginx
