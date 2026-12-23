# Shared by every bench/datasets/<name>/fetch.sh and load.sh. Source it; don't run it.
#
# psql runs inside the compose containers (docker compose exec) when they are up, so nothing needs a
# local psql; otherwise on_db uses the host's psql. Datasets live in the database `amigo` of the source,
# each in its own schema, and their live target schemas in `amigo` on staging and target.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CACHE="${AMIGO_BENCH_CACHE:-$REPO/bench/.cache}"   # downloads (git-ignored)

compose() { (cd "$REPO" && docker compose "$@"); }

# psql as the superuser on one database: on_db <source|staging|target> [psql args...]
# Inside the compose container when that service is running; otherwise (CI, where the databases are
# plain service containers) the host's psql on the service's port (SOURCE_PORT, STAGING_PORT,
# TARGET_PORT; default 5433, 5434, 5435) with POSTGRES_PASSWORD (from .env, else .env.example).
on_db() {
  local service=$1; shift
  if [ -n "$(compose ps --status running -q "$service" 2>/dev/null)" ]; then
    compose exec -T -e PGOPTIONS="-c client_min_messages=warning" "$service" psql -U postgres -d amigo -v ON_ERROR_STOP=1 -q "$@"
    return
  fi
  local port_var default
  port_var="$(echo "$service" | tr '[:lower:]' '[:upper:]')_PORT"
  case $service in source) default=5433 ;; staging) default=5434 ;; target) default=5435 ;; esac
  PGPASSWORD="$(admin_password)" PGOPTIONS="-c client_min_messages=warning" \
    psql -h "${PGHOST:-127.0.0.1}" -p "${!port_var:-$default}" -U postgres -d amigo -v ON_ERROR_STOP=1 -q "$@"
}

admin_password() {
  if [ -n "${POSTGRES_PASSWORD:-}" ]; then echo "$POSTGRES_PASSWORD"; return; fi
  local file="$REPO/.env"; [ -f "$file" ] || file="$REPO/.env.example"
  sed -n 's/^POSTGRES_PASSWORD=//p' "$file" | tail -1
}

# Download $url to $dest unless it is already there, then check its SHA-256 (a mismatch stops the load).
fetch_pinned() {
  local url=$1 dest=$2 sha=$3
  mkdir -p "$(dirname "$dest")"
  if [ ! -f "$dest" ]; then
    curl -sSfL --retry 3 -o "$dest.part" "$url"
    mv "$dest.part" "$dest"
  fi
  local got
  got=$(shasum -a 256 "$dest" | cut -d' ' -f1)
  if [ "$got" != "$sha" ]; then
    echo "SHA-256 mismatch for $dest: expected $sha, got $got (delete it to download again)" >&2
    exit 1
  fi
}

# Give amigo_reader read access to a source schema, and nothing more.
grant_reader() {
  on_db source -c "GRANT USAGE ON SCHEMA $1 TO amigo_reader;
                   GRANT SELECT ON ALL TABLES IN SCHEMA $1 TO amigo_reader;
                   REVOKE ALL ON SCHEMA public FROM PUBLIC;"
}

# The live target schema (empty tables, owned by amigo_writer) on staging and target, rebuilt from the
# reference DDL: live_schema <schema> <ddl dir with schema.sql, indexes.sql, constraints.sql>
live_schema() {
  local schema=$1 ddl=$2
  for service in staging target; do
    { echo "DROP SCHEMA IF EXISTS ${schema}_prev CASCADE; DROP SCHEMA IF EXISTS ${schema}_next CASCADE;"
      echo "DROP SCHEMA IF EXISTS $schema CASCADE;"
      echo "CREATE SCHEMA $schema AUTHORIZATION amigo_writer; GRANT USAGE ON SCHEMA $schema TO amigo_reader;"
      echo "SET ROLE amigo_writer; SET search_path = $schema;"
      cat "$ddl/schema.sql" "$ddl/indexes.sql" "$ddl/constraints.sql"
    } | on_db "$service"
  done
}

# Row counts of a source schema's tables: counts <schema>
counts() {
  on_db source -At -F ' ' -c "SELECT c.relname, (xpath('/row/n/text()', query_to_xml(
      format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text::bigint
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = '$1' AND c.relkind IN ('r', 'p') AND NOT c.relispartition ORDER BY 1"
}
