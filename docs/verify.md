# Verify mode

`amigo verify` runs Amigo's checker on its own, against a migration that
another tool already loaded: a hand-written script, dbt, pgloader, an ETL
job. There is no agent and no engine. Amigo reads the source and the target,
splits the source into chunks on its key, and writes the same report the full
pipeline produces: row counts and row hashes per chunk, the quarantine check,
the invariants, and sample rows for the chunks that failed.

## In the web UI

Open **Verify** in the top bar. An operator picks a checker config, which of
the server's databases to check (target or staging), the schema, and
optionally the quarantine table and run id. The page then shows the chunk
grid filling in as each chunk is checked, and the checks with their failing
chunks and sample rows when it finishes. Anyone who can read runs can read
verifications. Each start is in the audit log.

The UI and API use the server's own read-only connections (`SOURCE_DSN` and
`TARGET_READ_DSN` or `STAGING_READ_DSN`); a connection string can't be sent in
a request. To check other databases, use the command below. As everywhere in
the UI, values of tagged columns are shown only as descriptions.

The API is `POST /api/verifications` (`config`, `db`, `target_schema`,
`quarantine_table`, `run_id`), `GET /api/verifications` and
`GET /api/verifications/{id}`, which returns the state, each table's chunks
with their status, and the report.

## Running it from the command line

    export SOURCE_DSN=postgresql://reader@source-host/app
    export TARGET_READ_DSN=postgresql://reader@target-host/app
    amigo verify --config configs/my_migration.toml --schema public > report.json

The connection strings are read from environment variables (`SOURCE_DSN` and
`TARGET_READ_DSN` by default; `--source-env` and `--target-env` name others),
so passwords stay out of the command line and the shell history. The report
is printed as JSON on stdout, and `--output` also writes it to a file. A
one-line summary goes to stderr:

    amigo verify: 11/13 checks passed; failed: orders.row_count (11 of 11 chunks), orders.quarantine (11 of 11 chunks)

The exit code is 0 when every check passed, 1 when a check failed, and 2 when
verify mode refused to run or couldn't reach a database. That makes it usable
as a step in a deploy pipeline.

## The config

The checker config is the same file the pipeline uses (see
`configs/demo.toml`): for each table, the source table and key, how each
compared column maps from source to target, which source rows must be set
aside, and the whole-table invariants. `--schema` names the target schema that
holds the loaded tables; each table's name in the config is its name there.
The config's `target_ddl` files are not used.

## Read-only, enforced by the database

Both roles must be read-only, and Amigo checks this against the database's
own privileges before it runs a single check. It refuses to run when a role
is a superuser, can insert, update, delete or truncate in any table it can
see, or can create objects in any schema. A session's `read_only` setting can
be turned off by the session; grants can't. The role `seed/roles.sh` creates
for `amigo_reader` is an example of what passes. On Postgres 14 and older,
every role can create objects in the `public` schema by default; run
`REVOKE CREATE ON SCHEMA public FROM PUBLIC` once, or verify mode will refuse
the role.

## Rows the other tool set aside

If the config has a `quarantine` rule (for example, orders whose customer
doesn't exist), the checker expects those source rows to be set aside, not
loaded and not silently dropped. Tell verify mode where the other tool put
them with `--quarantine-table schema.table`. The table needs a `table_name`
column (the target table's name) and a `source_key` column (the source key,
castable to bigint). If it holds rows from several loads, add `--run-id` and
give it a `run_id` column too. To verify an Amigo run after cutover, give
`amigo_meta.rejected_rows` and the run's id (`mig-...`): Amigo looks up the
id its load stored the rows under.

Without `--quarantine-table`, nothing counts as set aside, so every row a
quarantine rule matches is reported as missing: the row count and quarantine
checks fail and name the keys. If your tool drops those rows on purpose,
remove the quarantine rule from the config and filter them out in the
source expressions instead.

To check a load that Amigo itself made, point it at Amigo's own table:

    amigo verify --config configs/demo.toml --schema app \
      --quarantine-table amigo_meta.rejected_rows --run-id run-...

## Without Python: the Go checker

`amigo-check` ([checker-go](../checker-go/README.md)) is a separate implementation of the same checks
in Go, as one binary. It takes the same options and writes the same report:

    amigo-check --config configs/demo.toml --schema app \
      --quarantine-table amigo_meta.rejected_rows --run-id run-...

A test runs both checkers on the correct transforms and on every planted bug and requires their
reports to match, so either can check the other.

## Limits

- Postgres on both sides, one source table per target table, a bigint key
  with the same name on both sides (the same limits as the pipeline).
- The source must not change while verify mode runs. Each side is read in
  one repeatable-read snapshot, but the two databases are separate snapshots.
- In the UI and API, only the databases the server is configured for.
