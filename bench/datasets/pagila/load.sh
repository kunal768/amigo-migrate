#!/usr/bin/env bash
# Loads Pagila into the compose source as the schema `pagila`, from scratch: downloads it (fetch.sh),
# plants the bad rows (bad_rows.sql), gives amigo_reader SELECT, and rebuilds the live target schema
# pagila_app (empty) on staging and target from bench/reference/pagila/ddl.
#
#   bench/datasets/pagila/load.sh
here="$(cd "$(dirname "$0")" && pwd)"
source "$here/../lib.sh"
start=$(date +%s)
"$here/fetch.sh"

on_db source -c "DROP SCHEMA IF EXISTS pagila CASCADE; CREATE SCHEMA pagila;"
# The dump qualifies everything with public.; move it to pagila.
sed -E 's/(^|[^a-zA-Z_])public\./\1pagila./g' "$CACHE/pagila/pagila-schema.sql" | on_db source
sed -E "s/^COPY public\./COPY pagila./; s/setval\('public\./setval('pagila./" "$CACHE/pagila/pagila-data.sql" | on_db source
on_db source < "$here/bad_rows.sql"
# The dump ends with GRANT ALL ON SCHEMA public TO PUBLIC, which would let amigo_reader create tables
# (Amigo's read-only check refuses the source then): grant_reader revokes it.
grant_reader pagila
on_db source -c "ANALYZE" >/dev/null
live_schema pagila_app "$REPO/bench/reference/pagila/ddl"

echo "pagila loaded in $(( $(date +%s) - start )) s. Rows:"
counts pagila
