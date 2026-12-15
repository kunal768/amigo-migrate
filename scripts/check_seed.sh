#!/usr/bin/env bash
# Seed check (the M0 gate in PLAN.md): rebuild all three databases from scratch and verify the seed.
# Usage: scripts/check_seed.sh   (exits non-zero if any check fails)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

[ -f .env ] || cp .env.example .env
set -a
# shellcheck source=/dev/null
source .env
set +a

echo "== Rebuilding databases (docker compose down -v && up --wait)"
docker compose down -v --remove-orphans >/dev/null 2>&1
start=$(date +%s)
if ! docker compose up -d --wait >/dev/null 2>&1; then
  echo "FAIL  docker compose up did not become healthy"; docker compose ps; exit 1
fi
echo "      all three databases healthy in $(( $(date +%s) - start ))s (includes seeding)"

fails=0
# check <label> <dsn> <sql returning: ok_bool|detail>
check() {
  local label=$1 dsn=$2 sql=$3 out
  out=$(psql "$dsn" -X -At -v ON_ERROR_STOP=1 -c "$sql" 2>&1)
  if [[ $? -eq 0 && $out == t\|* ]]; then
    printf "PASS  %-58s %s\n" "$label" "${out#t|}"
  else
    printf "FAIL  %-58s %s\n" "$label" "${out#f|}"; fails=$((fails + 1))
  fi
}

# denied <label> <dsn> <sql>: PASS only if Postgres refuses with "permission denied".
# The read_only GUC is switched off in its own statement first, so the write
# runs in a fresh read-write transaction and only the grants can stop it.
denied() {
  local label=$1 dsn=$2 sql=$3 out
  out=$(psql "$dsn" -X -At -v ON_ERROR_STOP=1 \
        -c "set default_transaction_read_only = off" -c "$sql" 2>&1)
  if [[ $? -ne 0 && $out == *"permission denied"* ]]; then
    out=${out#*ERROR:  }; printf "PASS  %-58s %s\n" "$label" "refused: ${out%%$'\n'*}"
  else
    printf "FAIL  %-58s %s\n" "$label" "NOT refused: $out"; fails=$((fails + 1))
  fi
}

# reader_locked <db label> <reader dsn> <schema> <table>: SELECT-only, enforced by grants.
reader_locked() {
  local db=$1 dsn=$2 schema=$3 table=$4
  check "$db: amigo_reader holds only SELECT on tables" "$dsn" \
    "select count(*) = 0, coalesce(string_agg(distinct privilege_type, ','), 'only SELECT')
     from information_schema.role_table_grants
     where grantee = 'amigo_reader' and privilege_type <> 'SELECT'"
  check "$db: amigo_reader is not superuser / createdb / createrole" "$dsn" \
    "select not (rolsuper or rolcreatedb or rolcreaterole), 'plain login role'
     from pg_roles where rolname = 'amigo_reader'"
  denied "$db: INSERT refused (read_only turned off)" "$dsn" \
    "insert into $schema.$table (id) values (-1)"
  denied "$db: DELETE refused (read_only turned off)" "$dsn" \
    "delete from $schema.$table"
  denied "$db: CREATE TABLE refused in $schema" "$dsn" \
    "create table $schema.amigo_probe (x int)"
  denied "$db: CREATE TABLE refused in public" "$dsn" \
    "create table public.amigo_probe (x int)"
  denied "$db: CREATE TEMP TABLE refused" "$dsn" \
    "create temp table amigo_probe (x int)"
}

S=$SOURCE_DSN
echo; echo "== Source: size"
check "customers ~100,000 (95k-105k)" "$S" \
  "select count(*) between 95000 and 105000, count(*) from legacy.customers"
check "orders ~1,000,000 (950k-1.05M)" "$S" \
  "select count(*) between 950000 and 1050000, count(*) from legacy.orders"
check "orphan orders ~0.1% (900-1,100), by anti-join" "$S" \
  "select count(*) between 900 and 1100, count(*) from legacy.orders o
   where not exists (select 1 from legacy.customers c where c.id = o.customer_id)"
check "no NULL customer_id (orphans are real ids)" "$S" \
  "select count(*) = 0, count(*) from legacy.orders where customer_id is null"

echo; echo "== Source: id gaps"
check "customer hole 20,001-21,500 is empty" "$S" \
  "select count(*) = 0, count(*) from legacy.customers where id between 20001 and 21500"
check "order hole 100,001-130,000 is empty" "$S" \
  "select count(*) = 0, count(*) from legacy.orders where id between 100001 and 130000"
check "scattered customer gaps outside the big holes" "$S" \
  "select count(*) > 100, count(*) || ' missing ids' from generate_series(1, 103000) g
   where g not between 20001 and 21500 and g not between 60001 and 62000
     and not exists (select 1 from legacy.customers c where c.id = g)"
check "scattered order gaps outside the big holes" "$S" \
  "select count(*) > 1000, count(*) || ' missing ids' from generate_series(1, 1045000) g
   where g not between 100001 and 130000 and g not between 500001 and 505000
     and not exists (select 1 from legacy.orders o where o.id = g)"

echo; echo "== Source: hard cases"
check "NULL emails" "$S"            "select count(*) > 0, count(*) from legacy.customers where email is null"
check "empty-string emails" "$S"    "select count(*) > 0, count(*) from legacy.customers where email = ''"
check "NULL phones" "$S"            "select count(*) > 0, count(*) from legacy.customers where phone is null"
check "empty-string phones" "$S"    "select count(*) > 0, count(*) from legacy.customers where phone = ''"
check "one-word names" "$S" \
  "select count(*) > 0, count(*) from legacy.customers where full_name !~ ' '"
check "three-word names" "$S" \
  "select count(*) > 0, count(*) from legacy.customers where array_length(string_to_array(full_name, ' '), 1) = 3"
check "non-ASCII names are ~15% (12-18%)" "$S" \
  "select avg((octet_length(full_name) > char_length(full_name))::int) between 0.12 and 0.18,
          round(100 * avg((octet_length(full_name) > char_length(full_name))::int), 1) || '%'
   from legacy.customers"
check "300-character names" "$S" \
  "select count(*) > 0, count(*) from legacy.customers where char_length(full_name) = 300"
check "300-character emails" "$S" \
  "select count(*) > 0, count(*) from legacy.customers where char_length(email) = 300"
check "amounts with padding (' 7.00 ')" "$S" \
  "select count(*) > 0, count(*) from legacy.orders where amount <> trim(amount)"
check "amounts with one decimal ('12.5')" "$S" \
  "select count(*) > 0, count(*) from legacy.orders where trim(amount) ~ '^\d*\.\d$'"
check "amounts with no decimal point ('1000')" "$S" \
  "select count(*) > 0, count(*) from legacy.orders where trim(amount) ~ '^\d+$'"
check "every amount is a valid number with <= 2 decimals" "$S" \
  "select count(*) = 0, count(*) || ' bad' from legacy.orders
   where trim(amount) !~ '^(\d+(\.\d{1,2})?|\.\d{1,2})$'"
check "status codes all in 1..4" "$S" \
  "select bool_and(status between 1 and 4), string_agg(distinct status::text, ',') from legacy.orders"
check "non-existent local times (2025-03-09 02:xx)" "$S" \
  "select count(*) > 0, count(*) from (
     select created_at t from legacy.customers union all select placed_at from legacy.orders) x
   where t >= '2025-03-09 02:00' and t < '2025-03-09 03:00'"
check "ambiguous local times (2025-11-02 01:xx)" "$S" \
  "select count(*) > 0, count(*) from (
     select created_at t from legacy.customers union all select placed_at from legacy.orders) x
   where t >= '2025-11-02 01:00' and t < '2025-11-02 02:00'"
check "hard-case block at start, middle, end (customers)" "$S" \
  "select count(*) = 3, string_agg(id::text, ',' order by id) from legacy.customers
   where full_name = 'Madonna' and id in (1, 50001, 102989)"
check "hard-case orphans at start, middle, end (orders)" "$S" \
  "select count(*) = 6, string_agg(id::text, ',' order by id) from legacy.orders o
   where id in (8, 9, 520008, 520009, 1044996, 1044997)
     and not exists (select 1 from legacy.customers c where c.id = o.customer_id)"

echo; echo "== Read-only access is enforced by grants"
reader_locked source  "$SOURCE_DSN"       legacy customers
reader_locked staging "$STAGING_READ_DSN" app    customers
reader_locked target  "$TARGET_READ_DSN"  app    customers

for side in staging target; do
  if [[ $side == staging ]]; then D=$STAGING_READ_DSN; else D=$TARGET_READ_DSN; fi
  echo; echo "== $side: empty app schema"
  check "app.customers exists and is empty" "$D" "select count(*) = 0, count(*) || ' rows' from app.customers"
  check "app.orders exists and is empty" "$D"    "select count(*) = 0, count(*) || ' rows' from app.orders"
  check "app.order_status enum lives in schema app" "$D" \
    "select count(*) = 1, string_agg(enum_range::text, '') from (
       select enum_range(null::app.order_status)) e, pg_type t join pg_namespace n on n.oid = t.typnamespace
     where t.typname = 'order_status' and n.nspname = 'app'"
  check "orders -> customers foreign key present" "$D" \
    "select count(*) = 1 and bool_and(convalidated), string_agg(conname || ' validated=' || convalidated, ',')
     from pg_constraint where conname = 'orders_customer_id_fkey'"
  check "secondary index orders_customer_id_idx present" "$D" \
    "select count(*) = 1, string_agg(indexname, ',') from pg_indexes where schemaname = 'app' and indexname = 'orders_customer_id_idx'"
  check "schema app is owned by amigo_writer" "$D" \
    "select nspowner::regrole::text = 'amigo_writer', nspowner::regrole::text from pg_namespace where nspname = 'app'"
done

echo; echo "== Fingerprint (should be identical on every rebuild)"
psql "$S" -X -At -c "select 'customers ' || md5(string_agg(md5(c::text), '' order by id)) from legacy.customers c"
psql "$S" -X -At -c "select 'orders    ' || md5(string_agg(md5(o::text), '' order by id)) from legacy.orders o"

echo
if (( fails == 0 )); then echo "SEED CHECK: PASS"; else echo "SEED CHECK: FAIL ($fails checks failed)"; exit 1; fi
