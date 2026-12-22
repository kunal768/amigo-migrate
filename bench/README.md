# MigrationBench

Datasets and hidden reference contracts for measuring how well a model drafts and carries out a
data migration. Work in progress: the runner and the leaderboard come later.

| Dataset | Source | What it is | Rows (largest table) |
| --- | --- | --- | --- |
| [demo-planted](datasets/demo-planted/README.md) | Postgres `legacy` | Amigo's synthetic demo, generated in the repo | ~1,000,000 orders at scale 1 |
| [pagila](datasets/pagila/README.md) | Postgres `pagila` | DVD rental, Pagila v3.1.0 | 16,055 payments |
| [chinook](datasets/chinook/README.md) | Postgres `chinook` | Music store, Chinook v1.4.5 | 8,715 playlist tracks |
| [pagila-mongo](datasets/pagila-mongo/README.md) | MongoDB `pagila` | Pagila customers as documents with embedded payments | 599 documents, 15,998 payments |

Each dataset has planted bad rows (NULLs where a value is expected, orphans, dates out of order,
messy text and types), so a contract that copies columns blindly fails.

## Layout

- `datasets/<name>/`: `load.sh` loads the dataset into the compose source from scratch (one command,
  safe to rerun) and creates the empty live target schema on staging and target from `ddl/` (the
  target schema). `task.md` is the task description a model under test is given. Downloaded datasets
  also have `fetch.sh` (pinned to a commit, every file checked against its SHA-256), `bad_rows.sql`
  and the upstream `LICENSE`. Downloads go to `bench/.cache/` (git-ignored); no upstream data is
  committed.
- `reference/<name>/`: the hidden answer key, which never reaches any prompt (CLAUDE.md):
  `config.toml` (the checker config, the definition of correct) and `transforms/` (hand-written
  transforms that pass every check). A model under test sees the source schema, the target schema
  and `datasets/<name>/task.md`, never anything under `reference/`.
- `check_reference.py`: runs a dataset's reference transforms through the real chunk engine (full
  load into staging), then the final check, prints the checks and timings as JSON, and rejects the
  load to free the shadow schema.

## Running it

    docker compose --profile mongo up -d --wait
    make bench-load          # all four datasets; AMIGO_SEED_SCALE applies to demo-planted
    make bench-reference     # every reference contract must pass every check

`pagila-mongo` needs `SOURCE_MONGODB_URI` in the environment or `.env` (see `.env.example`).
`make test` runs the demo-planted reference check and static checks on the other three
(`tests/test_bench_reference.py`).
