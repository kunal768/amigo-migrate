#!/usr/bin/env bash
# Loads Chinook into the compose source as the schema `chinook`, from scratch: downloads it (fetch.sh),
# plants the bad rows (bad_rows.sql), gives amigo_reader SELECT, and rebuilds the live target schema
# chinook_app (empty) on staging and target from bench/reference/chinook/ddl.
#
#   bench/datasets/chinook/load.sh
here="$(cd "$(dirname "$0")" && pwd)"
source "$here/../lib.sh"
start=$(date +%s)
"$here/fetch.sh"

on_db source -c "DROP SCHEMA IF EXISTS chinook CASCADE; CREATE SCHEMA chinook;"
# The script creates and connects to its own database (DROP DATABASE, CREATE DATABASE, \c chinook);
# drop those lines and run the rest in the schema chinook instead.
{ echo "SET search_path = chinook;"
  grep -v -E '^(DROP DATABASE|CREATE DATABASE|\\c )' "$CACHE/chinook/Chinook_PostgreSql.sql"
} | on_db source
on_db source < "$here/bad_rows.sql"
grant_reader chinook
on_db source -c "ANALYZE" >/dev/null
live_schema chinook_app "$REPO/bench/reference/chinook/ddl"

echo "chinook loaded in $(( $(date +%s) - start )) s. Rows:"
counts chinook
