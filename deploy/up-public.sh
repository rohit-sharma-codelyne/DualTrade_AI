#!/bin/sh
# Bring up the shared HTTP test server. Run this ON the server, from anywhere:
#   sh deploy/up-public.sh
set -eu
cd "$(dirname "$0")"
ENV_FILE=public.env
if [ ! -f "$ENV_FILE" ]; then
  python3 - <<'PY'
import base64, os, secrets
admin = secrets.token_urlsafe(18) + "Aa1!"
open("public.env", "w", encoding="utf-8").write(
    "POSTGRES_PASSWORD=%s\n"
    "DT_JWT_SECRET=%s\n"
    "DT_CREDENTIAL_ENCRYPTION_KEY=%s\n"
    "DT_BOOTSTRAP_ADMIN_EMAIL=admin@example.com\n"
    "DT_BOOTSTRAP_ADMIN_PASSWORD=%s\n"
    "PUBLIC_ORIGIN=http://187.77.184.102:8080\n"
    "WORKER_PUBLIC_HOST=\n"
    % (
        secrets.token_urlsafe(24),
        secrets.token_urlsafe(48),
        base64.b64encode(os.urandom(32)).decode(),
        admin,
    )
)
print("Created deploy/public.env")
print("Admin email: admin@example.com")
print("Admin password:", admin)
print("Save that password. It is not shown again.")
PY
fi
docker compose --env-file "$ENV_FILE" -f docker-compose.public.yml up -d --build
echo "Open ${PUBLIC_ORIGIN:-http://187.77.184.102:8080} (host port 8080 → Caddy :80)."
echo "For live MT5, set WORKER_PUBLIC_HOST in deploy/public.env to your Windows MT5 server IP, then re-run this script."
