#!/usr/bin/env bash
# Reloads the demo dataset from scratch: the synthetic legacy.customers and legacy.orders that
# docker-compose.yml seeds into the source at first start (seed/source/), at AMIGO_SEED_SCALE
# (default 1: ~100,000 customers, ~1,000,000 orders), and the live target schema app (empty) on
# staging and target. Nothing to download: the generator is in the repo, and deterministic.
#
#   AMIGO_SEED_SCALE=0.1 bench/datasets/demo-planted/load.sh
here="$(cd "$(dirname "$0")" && pwd)"
source "$here/../lib.sh"
start=$(date +%s)

on_db source -c "DROP SCHEMA IF EXISTS legacy CASCADE;"
cat "$REPO/seed/source/01_schema.sql" "$REPO/seed/source/02_seed.sql" |
  compose exec -T -e PGOPTIONS="-c client_min_messages=warning -c amigo.seed_scale=${AMIGO_SEED_SCALE:-1}" \
    source psql -U postgres -d amigo -v ON_ERROR_STOP=1 -q >/dev/null
grant_reader legacy
live_schema app "$REPO/bench/reference/demo-planted/ddl"

echo "demo-planted loaded in $(( $(date +%s) - start )) s (scale ${AMIGO_SEED_SCALE:-1}). Rows:"
counts legacy
