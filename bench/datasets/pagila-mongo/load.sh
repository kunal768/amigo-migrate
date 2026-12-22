#!/usr/bin/env bash
# Loads pagila-mongo from scratch: loads Pagila into the Postgres source (../pagila/load.sh), starts
# the compose MongoDB (profile mongo) if it isn't running, builds the collection pagila.customers from
# it (build.py), and rebuilds the live target schema pagila_mongo_app (empty) on staging and target
# from bench/reference/pagila-mongo/ddl. amigo_reader already has read on the Mongo database pagila
# (seed/mongo_roles.js).
#
#   bench/datasets/pagila-mongo/load.sh
here="$(cd "$(dirname "$0")" && pwd)"
source "$here/../lib.sh"
start=$(date +%s)
"$here/../pagila/load.sh" >/dev/null

compose --profile mongo up -d --wait mongo >/dev/null 2>&1
# SOURCE_DSN and the passwords come from .env; MONGODB_ADMIN_URI defaults to the compose admin user.
if [ -f "$REPO/.env" ]; then set -a; source "$REPO/.env"; set +a; fi
export MONGODB_ADMIN_URI="${MONGODB_ADMIN_URI:-mongodb://amigo_admin:${POSTGRES_PASSWORD:-amigo_admin}@localhost:27017/?authSource=admin}"
(cd "$REPO" && uv run --quiet python -I "$here/build.py")
live_schema pagila_mongo_app "$REPO/bench/reference/pagila-mongo/ddl"

echo "pagila-mongo loaded in $(( $(date +%s) - start )) s."
