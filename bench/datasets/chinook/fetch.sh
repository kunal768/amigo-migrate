#!/usr/bin/env bash
# Downloads the Chinook PostgreSQL script at a pinned commit (tag v1.4.5) into bench/.cache/chinook
# and checks its SHA-256.
source "$(dirname "$0")/../lib.sh"
COMMIT=4a944a942426e1f3263fe539155fb7ef92b04b4a   # tag v1.4.5
BASE="https://raw.githubusercontent.com/lerocha/chinook-database/$COMMIT"
fetch_pinned "$BASE/ChinookDatabase/DataSources/Chinook_PostgreSql.sql" "$CACHE/chinook/Chinook_PostgreSql.sql" \
  e3fde5c1a5b51a2a91429a702c9ca6e69ba56e6c7f5e112724d70c3d03db695e
echo "chinook: downloaded and checked ($CACHE/chinook)"
