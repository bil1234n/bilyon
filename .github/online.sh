#!/usr/bin/env bash
# The online test system in miniature, for the checks: PostgreSQL behind PgBouncer in transaction mode (what Neon's pooled
# address is), two server processes that share nothing but the database, and no Redis.
set -euo pipefail
cd "$(dirname "$0")/../backend"
sudo apt-get install -y -q pgbouncer > /dev/null
docker run -d --rm --name bilyon-db -e POSTGRES_USER=bilyon -e POSTGRES_PASSWORD=ci -p 5432:5432 postgres:17-alpine > /dev/null
until docker exec bilyon-db pg_isready -q -U bilyon -h localhost; do sleep 1; done
printf '"bilyon" "ci"\n' > /tmp/users.txt
cat > /tmp/pgbouncer.ini <<'INI'
[databases]
* = host=127.0.0.1 port=5432
[pgbouncer]
listen_addr = 127.0.0.1
listen_port = 6543
auth_type = scram-sha-256
auth_file = /tmp/users.txt
pool_mode = transaction
pidfile = /tmp/pgbouncer.pid
logfile = /tmp/pgbouncer.log
INI
/usr/sbin/pgbouncer -d /tmp/pgbouncer.ini

uv sync -q --locked --no-dev
export PATH="$PWD/.venv/bin:$PATH"
while IFS='=' read -r name value; do export "$name=${value//\"/}"; done < <(python manage.py bilyon_genkeys)
export DJANGO_SETTINGS_MODULE=config.settings.online \
  DATABASE_URL=postgres://bilyon:ci@127.0.0.1:6543/bilyon DATABASE_URL_UNPOOLED=postgres://bilyon:ci@127.0.0.1:5432/bilyon \
  DB_POOLED=1 BILYON_PUBLIC_URL=https://bilyon.example DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost TRUSTED_PROXY_COUNT=1 \
  BILYON_TEST_CODE=395172 BILYON_DEMO_PIN=730264 BILYON_DEMO_GUEST_PIN=618350 BILYON_HOUSEKEEPING=traffic \
  SECURE_SSL_REDIRECT=false BILYON_RP_ID=localhost BILYON_RP_ORIGINS=http://localhost:8081 \
  BILYON_OTP_MAX_PER_IP_HOUR=5000 THROTTLE_AUTH=5000/min THROTTLE_ANON=5000/min THROTTLE_USER=5000/min
python manage.py bilyon_release
exec uvicorn config.asgi:application --host 127.0.0.1 --port 8000 --workers 2 --no-proxy-headers
