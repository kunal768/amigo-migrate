#!/usr/bin/env bash
# Prepare three plain Postgres servers the way docker-compose's init scripts do:
# roles and grants, the legacy schema and seed (source), the app schema (staging,
# target). For CI, where service containers can't mount init scripts.
#
#   AMIGO_SEED_SCALE=0.1 scripts/ci_init_db.sh            # ports 5433/5434/5435
#   SOURCE_PORT=6433 STAGING_PORT=6434 TARGET_PORT=6435 scripts/ci_init_db.sh
set -euo pipefail
cd "$(dirname "$0")/.."
set -a
# shellcheck source=/dev/null
source "${ENV_FILE:-.env.example}"
set +a

export PGHOST=${PGHOST:-127.0.0.1} PGUSER=postgres PGPASSWORD="$POSTGRES_PASSWORD" PGDATABASE=amigo
export POSTGRES_USER=postgres POSTGRES_DB=amigo
SCALE=${AMIGO_SEED_SCALE:-1}
APP_SQL=$(mktemp)
SHOP_SQL=$(mktemp)
sed "s#/amigo/#$PWD/seed/#g" seed/target/01_app.sql > "$APP_SQL"
sed "s#/amigo/#$PWD/seed/#g" seed/target/02_shop.sql > "$SHOP_SQL"

wait_ready() { for _ in $(seq 1 60); do pg_isready -q -p "$1" && return; sleep 1; done; echo "port $1 not ready"; exit 1; }

init() {  # init <port> <create_writer>
  local port=$1
  wait_ready "$port"
  PGPORT=$port AMIGO_CREATE_WRITER=$2 bash seed/roles.sh
}

echo "== source (seed scale $SCALE)"
init "${SOURCE_PORT:-5433}" 0
PGPORT=${SOURCE_PORT:-5433} psql -q -v ON_ERROR_STOP=1 -f seed/source/01_schema.sql
PGPORT=${SOURCE_PORT:-5433} PGOPTIONS="-c amigo.seed_scale=$SCALE" psql -q -v ON_ERROR_STOP=1 -f seed/source/02_seed.sql >/dev/null
for db in staging target; do
  port_var="$(echo "$db" | tr '[:lower:]' '[:upper:]')_PORT"; port=${!port_var:-$([ "$db" = staging ] && echo 5434 || echo 5435)}
  echo "== $db"
  init "$port" 1
  PGPORT=$port psql -q -v ON_ERROR_STOP=1 -f "$APP_SQL"
  PGPORT=$port psql -q -v ON_ERROR_STOP=1 -f "$SHOP_SQL"
done
rm -f "$APP_SQL" "$SHOP_SQL"
PGPORT=${SOURCE_PORT:-5433} psql -At -c "SELECT 'source: ' || (SELECT count(*) FROM legacy.customers) || ' customers, ' || (SELECT count(*) FROM legacy.orders) || ' orders'"
