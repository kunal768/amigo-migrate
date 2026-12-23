# Projects and configuration

An Amigo project is a folder. `amigo init` creates one:

    amigo init my-migration
    cd my-migration

| File | What it holds |
| --- | --- |
| `amigo.toml` | Marks the folder as a project, and names the default checker config and task. |
| `configs/migration.toml` | The checker config: tables, column mapping, quarantine rules, invariants. |
| `configs/models.toml` | Model endpoints and per-run budgets ([docs/models.md](models.md)). |
| `tasks/migration.md` | The task description the agent reads. |
| `ddl/` | The target's tables, indexes and foreign keys, applied to the shadow schema each run. For a target with no tables yet, `ddl/<name>/` can be drafted and approved ([Drafting the target DDL](target-ddl.md)). |
| `.env.example` | The connection strings and keys to put in `.env`. |

The CLI and the server use the folder named by `AMIGO_PROJECT`, else the
nearest folder at or above the current one that has an `amigo.toml`, else the
current folder. This repository is itself a project: the demo.

## amigo.toml

```toml
[project]
name = "shop"
config = "migration"   # configs/migration.toml is the default --config
task = "migration"     # tasks/migration.md is the default --task
```

## .env

Connection strings and keys live in `.env` in the project folder, never in a
config file. `.gitignore` from `amigo init` keeps it out of version control.

| Variable | Role | Used by |
| --- | --- | --- |
| `SOURCE_DSN` | SELECT-only | the agent (schema), the engine (COPY out), the checker |
| `STAGING_DSN` | writer | sample runs |
| `STAGING_READ_DSN` | SELECT-only | checks and status of sample runs |
| `TARGET_READ_DSN` | SELECT-only | checks, status, verify mode |
| `TARGET_WRITE_DSN` | writer | the engine and cutover only |
| `AMIGO_STATE_DB` | | runs, events and the audit log (default `amigo.sqlite` in the project) |
| `AMIGO_MODELS_FILE` | | another models file (default `configs/models.toml`) |
| `AMIGO_COOKIE_SECURE` | | `1` when the UI is served over HTTPS |

A read role must have SELECT and nothing else: the database, not a session
setting, is what keeps it read-only. `seed/roles.sh` shows how the demo
creates `amigo_reader` and `amigo_writer`.

## The checker config

The checker config says what "correct" means. A person writes it, and the
agent never sees it, so a transform can't be written to match its own
answer key. SQL expressions use the alias `s` for a source row and `t` for a
target row. `{target}` is replaced by the schema being checked and
`{source_tz}` by `source_timezone`.

### Top level

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Shown in reports. |
| `source_timezone` | required | The zone of the source's `timestamp` columns (local time, no offset stored). |
| `target_schema` | `app_next` | The shadow schema each run loads into. |
| `live_schema` | `app` | The schema applications read. Cutover renames it to `<live_schema>_prev` and the shadow schema to this name. |
| `quarantine_table` | `amigo_meta.rejected_rows` | Where transforms put the rows they set aside. |
| `source.kind` | `postgres` | `postgres`, or `mongodb` for a MongoDB source ([mongodb.md](mongodb.md)). |
| `source.database` | none | `mongodb`: the database that holds the collections. |
| `target_ddl.schema_file` | required | `CREATE TABLE` statements, unqualified; paths are relative to the config file. |
| `target_ddl.indexes_file` | required | Indexes, added after the load. |
| `target_ddl.constraints_file` | required | Foreign keys, added `NOT VALID` after the load and then validated. |

Every `source_table` must be in the same source schema.

### `[[tables]]`

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | The target table, and its name in the quarantine table. |
| `source_table` | required | The schema-qualified source table. Never `amigo_landing`: the checker reads the real source. |
| `key` | `id` | A bigint key with the same name on both sides. Chunks are key ranges. |
| `expected_ratio` | `1.0` | Target rows (loaded plus quarantined) per source row. |
| `rows` | none | MongoDB: an array field whose elements each become one target row. |
| `target_key` | `key` | The target column that holds the source key. Required for MongoDB, where the key is `_id`. |
| `chunk_rows` | `10000` | Rows per chunk. |
| `sample` | `edges` | What a sample run loads: `full` (every chunk, for a parent table that children look up), `edges` (the first, middle and last chunks) or `referenced` (only the rows that sampled child chunks point at). |
| `referenced_by` | `[]` | With `sample = "referenced"`: the child tables and the source columns that hold this table's key, as `[{ table = "orders", column = "customer_id" }]`. The children must use `sample = "edges"`. |
| `transform_languages` | `["sql"]` | The languages a transform for this table may be written in: `"sql"` and, to allow it, `"python"` (run in a Docker sandbox; see [python-transforms.md](python-transforms.md)). Say in the task description which tables may use Python. |

### `[[tables.columns]]`

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | The column's name in reports. |
| `type` | required | `text`, `int`, `numeric` or `timestamp`: how values are normalized before hashing. |
| `source` | required | SQL over `s` that gives the expected value. |
| `target` | required | SQL over `t` that gives the loaded value. |
| `scale` | `2` | For `numeric`: digits after the point before hashing. |
| `sensitive` | `false` | Never sent to a model as a value, under any policy, and shown to people only as a description. Tables with sensitive columns may only use `internal` endpoints. A key column can't be sensitive. |

### `[tables.quarantine]`

| Field | Meaning |
| --- | --- |
| `reason` | The reason recorded with each quarantined row. |
| `orphan_condition` | SQL over `s` on the real source: true when the row must be set aside rather than loaded. The checker requires the quarantined keys to be exactly these. A rule that comes out NULL (a comparison with a NULL column, such as `s.return_date < s.rental_date` for a rental not yet returned) means the row is loaded, as a transform's `WHERE` reads it. |

### `[[invariants]]`

Whole-table facts, checked after the load. Set exactly one of `source` and
`expected`.

| Field | Meaning |
| --- | --- |
| `name`, `description` | Shown in reports. |
| `target` | A query on the target that returns one value. |
| `source` | A query on the source whose value the target must equal. |
| `expected` | A fixed value the target must equal instead. |
