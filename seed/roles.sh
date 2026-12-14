#!/usr/bin/env bash
# Creates Amigo's login roles. Runs once, on first container start.
#   amigo_reader: read-only. Used by the agent and the checker.
#   amigo_writer: owns the app schemas (staging/target only). Used by the
#                 engine and cutover, never by the checker or agent.
set -euo pipefail

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v reader_pw="$AMIGO_READER_PASSWORD" \
  -v writer_pw="$AMIGO_WRITER_PASSWORD" \
  -v create_writer="$AMIGO_CREATE_WRITER" <<'SQL'
-- Lock the database down first: by default PUBLIC may CONNECT and create
-- TEMP tables, so a "read-only" role could still write temp data.
REVOKE ALL ON DATABASE amigo FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- amigo_reader gets CONNECT, and later USAGE + SELECT per schema. Nothing
-- else, so the database itself refuses any write. read_only is a second,
-- weaker layer (a session could SET it off; the grants still hold).
CREATE ROLE amigo_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
  PASSWORD :'reader_pw';
ALTER ROLE amigo_reader SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE amigo TO amigo_reader;

SELECT :'create_writer' = '1' AS create_writer \gset
\if :create_writer
  CREATE ROLE amigo_writer LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    PASSWORD :'writer_pw';
  GRANT CONNECT, CREATE, TEMP ON DATABASE amigo TO amigo_writer;
  -- Tables the writer creates later (app_next, amigo_meta, ...) become
  -- SELECT-only for the reader; the writer still grants schema USAGE.
  ALTER DEFAULT PRIVILEGES FOR ROLE amigo_writer
    GRANT SELECT ON TABLES TO amigo_reader;
\endif
SQL
