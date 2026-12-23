#!/usr/bin/env bash
# Downloads Pagila at a pinned commit (tag pagila-v3.1.0) into bench/.cache/pagila and checks each
# file's SHA-256. v3.1.0, not 4.x: Pagila 4 needs PostgreSQL 18 (uuidv7(), VIRTUAL generated columns,
# the vector extension), and docker-compose.yml runs PostgreSQL 17.
source "$(dirname "$0")/../lib.sh"
COMMIT=fef9675714cfba1756df4719b5e36075a7ddf90e   # tag pagila-v3.1.0
BASE="https://raw.githubusercontent.com/devrimgunduz/pagila/$COMMIT"
fetch_pinned "$BASE/pagila-schema.sql" "$CACHE/pagila/pagila-schema.sql" 8ce358e4c8014087b85296694a0893887bd7a4190e3ce407f2721b86b98e5707
fetch_pinned "$BASE/pagila-data.sql"   "$CACHE/pagila/pagila-data.sql"   fb81bec377687c83e11d2a24916ae28656d85550bf0ada798305bf7e2af9823b
echo "pagila: downloaded and checked ($CACHE/pagila)"
