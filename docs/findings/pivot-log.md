# Pivot log

What was done per milestone of the pivot (the model drafts the contract, a person approves it, the
checker proves the result; MigrationBench), with timings, what broke, and decisions with the reason.

Machine: Apple M1, 16 GB RAM, macOS 26, Docker 29.2.1, uv 0.12.13, Python 3.12.7, Node 22.14.0,
Go 1.21.0.

Gate commands, run at every gate: `uv run ruff check .`, `make test`, `make test-ui`, `make e2e`,
`cd checker-go && go test ./...`, `uv run --group docs mkdocs build --strict`.

## Milestone 0: baseline (2026-12-22)

Branch `pivot/m0-baseline`, from `main` at d2aa4ab (PR #57 merged).

- `git pull`: main fast-forwarded 3f01ea4 -> d2aa4ab (PRs #56 and #57).
- `docker compose up -d --wait`: source, staging and target healthy. The databases were left as they
  were: the source holds the full-size demo seed (1,000,150 orders) plus the `pagila` schema from the
  Dec 22 real-data test. So `make test` ran at full size, not at `AMIGO_SEED_SCALE=0.1`; the suite
  reads its expected values from the source and passes at any scale. Rebuilding at 0.1 means
  `docker compose down -v`, which deletes the volumes, so it was not done without asking.

| Command | Result | Time |
| --- | --- | ---: |
| `uv run ruff check .` | pass | 3 s |
| `make test` | 445 passed, 1 failed (see below) | 23 min 8 s |
| `make test-ui` | 15 passed (5 files) | 13 s |
| `make e2e` | 104 passed | 5 min 11 s |
| `go test ./...` | ok | 3 s |
| `mkdocs build --strict` | pass | 5 s |

- The one failure, `tests/test_api.py::test_catalog_lists_configs_endpoints_and_tasks_for_every_role`,
  came from the working tree, not from main: the untracked Dec 22 files `configs/pagila*.toml` and
  `tasks/pagila*.md` show up in the catalog the test lists. With those four files moved aside the test
  passes (1 passed, 0.6 s), and they were moved back. Decision: in milestone 2 the Pagila contract
  moves to `bench/reference/pagila/`, out of `configs/` and `tasks/`, so the demo project's catalog
  stays what the test expects.

Gate: passes.
