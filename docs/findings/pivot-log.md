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

## Milestone 1: open bugs from the real-data test (2026-12-22)

Branch `pivot/m1-real-data-bugs`, from `pivot/m0-baseline`.

### NULL quarantine rule, both checkers

- `amigo/checker/queries.py` `_orphan_condition` and `checker-go/sql.go` `orphanCondition` now return
  `coalesce((<rule>), false)`: a rule that comes out NULL means "load the row". One line in
  docs/config.md.
- Test fixture `tests/null_rule.py`: the demo's orders rule plus `OR (customer's email) LIKE
  '%@test.invalid'`, which is NULL for orders of customers with a NULL email and never true. The
  test first asserts the rule really is NULL for some source rows.
- `tests/test_verify.py`: loading those rows passes (pipeline and verify mode); a planted transform
  that quarantines them fails `orders.quarantine` (naming the wrongly quarantined keys) and
  `orders.content_hash`. With the old `queries.py` restored for one run, the first test fails
  (`assert report.passed`), so it catches the bug.
- `tests/test_go_checker.py`: the same two cases through the Go binary; the reports match check by
  check.

### MongoDB read-only check

- `amigo/connections.py` `test_mongodb` runs `connectionStatus` with `showPrivileges: true` on the
  source database (from the checker config's `[source] database`, else the URI's path). Refused, in
  the same shape as `test_postgres` (`ok: False, not_read_only: True`, with a hint to grant only
  `read`): a write role (`readWrite`, `dbOwner`, `dbAdmin`, `root`, `*AnyDatabase`, `restore`...)
  on the source database or server-wide, any privilege with `insert`, `update`, `remove`,
  `createCollection`, `dropCollection`, `dropDatabase` (and `createIndex`, `dropIndex`, `collMod`,
  `renameCollectionSameDB`, `convertToCapped`, `bypassDocumentValidation`) on it, and a connection
  with no authenticated user (no access control, or not logged in). Write access to another database
  doesn't count when the source database is known.
- `refuse_unless_connected` now rechecks a MongoDB source at run start (it skipped it before).
- Tests: `tests/test_mongodb_readonly.py`, with a fake client (read role, readWrite, a custom role
  with insert, writes to another database, no auth), the API run-start refusal, and two live tests:
  a connection that isn't logged in is refused (CI's server and the compose one), and on the compose
  server `amigo_reader` passes while `amigo_admin` (root) is refused.
- **Decision: the compose `mongo` service now runs with access control.** Without it every MongoDB
  run against the documented demo would be refused by the new check. `seed/mongo_roles.js` creates
  `amigo_reader` with the `read` role on `shop` and `pagila` on a fresh volume; the seed script
  writes as `amigo_admin` (`MONGODB_ADMIN_URI`). `.env.example` and docs/mongodb.md say so. The
  local volume was kept: the two users were created while the server still ran without auth, then it
  was restarted with `--auth`. Live check: `amigo_reader` can't insert (OperationFailure).
- CI's MongoDB service still has no users; nothing in CI starts a MongoDB run, so nothing changes
  there.

### Setup switches the source between PostgreSQL and MongoDB

- `PUT /api/setup/source {kind, database}`: admin only, audited (`source_changed`,
  `source_change_rejected`), rewrites only the `[source]` table of the project's checker config with
  tomlkit (added at the end when missing; comments and order kept; a test diffs the file).
  Switching kind removes the saved login of the old kind from `.env` (`envfile.unset_values`) and
  forgets both source slots' last test results.
- **Decision: the switch validates `[source]`, not the whole config.** The demo's and the
  `amigo init` template's tables are written for PostgreSQL (key `id`, SQL expressions), so with
  `kind = "mongodb"` the file no longer validates ("customers: a MongoDB table is keyed on _id").
  Refusing would make the switch unusable for exactly the configs a new user has. The response
  carries `config_error`, the onboarding Tables step shows it, and runs can't start until the tables
  fit. Onboarding and the run-start check now read `[source]` from the TOML directly
  (`configs.read_source`), so a config with invalid tables still reports the right kind.
- UI: a "Reads from: PostgreSQL / MongoDB" radio group on the Source card, a Database field for
  MongoDB, and a note before switching that it clears the saved source login.
  `frontend/src/lib/onboarding.ts` has `sourceOf()`, and the Tables hint names the source.
- The e2e server now keeps `.env` writes in its scratch folder (`settings.PROJECT_ROOT = work`);
  before, a connection saved in a browser test would have been written to the checkout's `.env`.
- Tests: API (switch, comments kept, login and test results cleared, database-only change keeps the
  login, validation, admin only, audit) and an e2e step that switches to MongoDB, sees the Tables
  step's error, switches back and reconnects the source.
- The Setup databases step is now in the screenshot set (`setup_databases`,
  `setup_source_mongodb`). That exposed two older problems, fixed: the page overflowed by 68 px at
  390 px wide (the step list's grid column had no `min-w-0`), and the "Done" badge failed axe colour
  contrast in light mode.

### Smaller fixes

- New run: Dry run is on by default while the project has no run yet (`?dry=1` / `?dry=0` still
  decide).
- Run page header: tokens and cost are summed from `model_call` events while the run is going
  (`frontend/src/lib/usage.ts`, with a Vitest test), and the run row's totals are used once it has
  them.
- CLI: `main()` prints connection, config (pydantic, TOML, missing file), engine, cutover, run and
  verify refusals and model/budget errors as one line with a hint and exits 2. `--debug` or
  `AMIGO_DEBUG=1` shows the traceback; an unexpected exception (a bug) always does.
- **Decision: a verified `amigo load` is not cleared by `amigo load`.** A verified full load is
  waiting for a person's decision, the same as an orchestrated run in AWAITING_APPROVAL; a new load
  that silently dropped it would skip that decision. Added `amigo reject <run_id> --reason ... --user
  ...`, and the engine's refusal now names it: "resume or abandon a loading run; finalize a loaded
  one; cut over or reject a verified one".
- Review asked whether `amigo reject` needs the same permission and writes the same audit entry as
  Reject on the run page. The first version did neither (no user at all), so it was changed before
  the commit. It now signs in with the user's password through `AuthStore.login` (same throttling and
  lockout; `login_failed` / `login_blocked` audited), revokes that session at once, needs the
  `decide` permission (approver; refusal audited as `denied` with `permission: decide`), applies
  separation of duties to `mig-` runs (refusal audited as `denied`, `reason: separation_of_duties`),
  then calls `Orchestrator.reject` (mig-) or `cutover.reject` (run-) and audits `rejected` with the
  user, the approver role, the run, the reason and (mig-) the config hash: the run page's entry, plus
  `via: cli`. Tests: operator refused, approver rejects, wrong password, separation of duties.
  `amigo cutover --approved-by` still took a name without checking it; closed before milestone 2
  (below).
- Docs: CHANGELOG (Unreleased) and a docs/mongodb.md section for a compose `mongo` volume made
  before access control: add the two users and keep the documents (checked on a throwaway
  `mongo:7 --auth` container: the users are created and the Source test then passes), or start
  fresh.

### Other

- The Dec 22 files `configs/pagila*.toml` and `tasks/pagila*.md` were moved out of the demo project
  (they made the catalog test fail) into `bench/reference/pagila/` and `bench/reference/pagila-mongo/`
  for milestone 2.

Gate (before the commit): ruff pass; `make test` 468 passed (26 min 30 s, full-size seed);
`make test-ui` 18 passed; `make e2e` 113 passed (5 min 7 s); `go test ./...` ok; mkdocs strict
pass. After review, `amigo reject` got authentication, the approver check and the audit entries;
ruff, `gen_reference.py --check` and the CLI-related tests (test_cli_errors, test_project,
test_prune, test_boundaries, test_mkdocs_hooks, test_verify without the planted-bug cases: 49
passed) were rerun before the commit. Setup screenshots approved. Committed 6f97b99.

## Milestone 1, follow-up: `amigo cutover` checks who approves

Asked for in review, on `pivot/m1-real-data-bugs`, before milestone 2.

- `amigo cutover` now signs in and checks the same way as `amigo reject`: one helper,
  `cli._decider`, does the password sign-in (`AuthStore.login`, throttling and lockout, failures
  audited), closes the session, requires `decide` (approver; refusal audited as `denied`), and applies
  separation of duties to `mig-` runs (refusal audited as `denied`, `reason: separation_of_duties`).
  The cutover then records the signed-in username as the approver and is audited as `approved`
  (`load_run_id`, the config hash for `mig-` runs, `via: cli`); a refused cutover (InvalidTransition,
  CutoverError) is audited as `approve_refused` with the reason, as the API does, then printed as one
  line.
- **Decision: `--approved-by` is kept as a checked alias of `--user`.** Scripts that pass it keep
  working only if the name is an Amigo user with the approver role who can sign in; a free-form name
  ("Someone Else") is refused like a wrong password. `amigo cutover` also accepts `mig-` ids now
  (`Orchestrator.approve`), as `amigo reject` does.
- Tests (tests/test_cli_errors.py): operator refused and approver approves (with the audit trail),
  wrong password (both flags) and an unknown name, separation of duties on a `mig-` run, and a refused
  cutover audited as `approve_refused`.
- **Engine tests changed how they call the CLI, not what they check.** `test_cutover_and_rollback`
  and `test_discard_prev_needs_the_run_id_retyped` ran `amigo cutover --approved-by "Test Approver"`.
  They now sign in as `test_approver`, an approver in a scratch state DB (module fixture), and the
  schema-comment assertion expects that username instead of the free-form name. Every other assertion
  is unchanged.

- Gate, at `AMIGO_SEED_SCALE=0.1` (the reset below happened first): ruff pass; `make test` 474
  passed (pytest's own time 4 min 25 s; 53 min of wall time, because the Mac went to sleep on battery
  from 09:17 to 10:06 during the run, per `pmset -g log`); `make test-ui` 18 passed; `make e2e` 113
  passed (3 min 40 s); `go test ./...` ok; mkdocs strict pass.

## Between milestones 1 and 2: databases reset to AMIGO_SEED_SCALE=0.1

- Saved the Dec 22 `pagila` schema from the source first: `pg_dump -n pagila`, custom format and
  plain SQL, in `~/amigo-pivot-scratch/pagila-dec22-source.{dump,sql}` (outside the repo). 21 tables
  with data; customer 599, rental 16,044, payment 16,055.
- Removed only the three Postgres volumes (`docker compose rm` source, staging, target, then
  `docker volume rm`), not `docker compose down -v`, which would also have removed the MongoDB volume
  with its `shop` and `pagila` collections.
- `AMIGO_SEED_SCALE=0.1 docker compose up -d --wait`: 3.3 s; 9,896 customers, 100,032 orders,
  `amigo.seed_scale` = 0.1.
- To do in milestone 10: reseed at full size for the final gate.

## Milestone 2: real datasets as fixtures

Branch `pivot/m2-datasets`, from `pivot/m1-real-data-bugs`.

What was built (`bench/`, see `bench/README.md`):

- `bench/datasets/{demo-planted,pagila,chinook,pagila-mongo}/`, each with a one-command `load.sh`
  that loads the dataset into the compose source from scratch (safe to rerun), grants `amigo_reader`
  SELECT on its schema, and recreates the empty live target schema on staging and target. Pagila and
  Chinook have `fetch.sh` (pinned commit, SHA-256 for every file), `bad_rows.sql` and the upstream
  `LICENSE`; downloads go to `bench/.cache/` (git-ignored). Shared helpers in `bench/datasets/lib.sh`
  run psql inside the compose containers, so no local psql or password is needed.
- `bench/reference/<dataset>/`: `config.toml`, `task.md`, `ddl/`, and hand-written `transforms/`.
- `bench/check_reference.py`: full load of the reference transforms through the real chunk engine
  into staging, FINAL_CHECK, JSON summary with timings, then `cutover.reject` to free the shadow
  schema. It calls the library directly (like the tests), so it doesn't sign in as an approver.
- `make bench-load`, `make bench-reference`; `tests/test_bench_reference.py` (12 tests: each contract
  is complete, each dataset folder has its scripts and README, downloads are pinned, the
  demo-planted copies match `configs/demo.toml`, `tasks/demo.md`, the seed DDL and the correct
  transforms, and the demo-planted reference passes every check live).

Results, at `AMIGO_SEED_SCALE=0.1`, from an empty `bench/.cache/` (downloads included):

| Dataset | Load from scratch | Tables / rows of the largest | Reference checks | Load + final check |
| --- | --- | --- | --- | --- |
| demo-planted | 1–2 s | 2 / 100,032 orders | 14/14 | 1.0 s + 1.4 s |
| pagila | 4–5 s | 15 / 16,055 payments | 37/37 | 0.6 s + 0.5 s |
| chinook | 1–3 s | 11 / 8,715 playlist tracks | 38/38 | 0.5 s + 0.3 s |
| pagila-mongo | 5 s (includes pagila) | 599 documents / 15,998 payments | 16/16 | 0.7 s + 0.6 s |

`make bench-load` took 9 s and `make bench-reference` 8 s. Checks per dataset: foreign keys (1 demo, 5
pagila, 5 chinook, 1 pagila-mongo), row count, content hash and quarantine per table, and invariants
(7 demo, 14 pagila, 12 chinook, 9 pagila-mongo).

Decisions, with reasons:

- **Pagila v3.1.0, not 4.x.** Pagila 4 needs PostgreSQL 18 (`uuidv7()`, virtual generated columns,
  the vector extension); compose runs 17.
- **Every dataset lives in the database `amigo`, each in its own schema** (`legacy`, `pagila`,
  `chinook`), with its own live target schema (`app`, `pagila_app`, `chinook_app`,
  `pagila_mongo_app`). The Dec 22 test used a separate `pagila` database on each server; one
  database means the existing DSNs and `amigo_reader` grants work for every dataset unchanged.
- **The Pagila contract and task are the Dec 22 ones** (`configs/pagila.toml`, task v2), with
  `app_next` renamed to `pagila_app_next`. One change: the rentals quarantine rule is now plain
  `s.return_date < s.rental_date`; the Dec 22 `coalesce(..., false)` workaround is not needed since
  milestone 1 made a NULL rule mean "load" in both checkers.
- **Chinook is new.** Seven target tables with money in cents, a genre-name lookup that needs an
  outer join, trimmed and lowercased emails, orphan invoices quarantined, and invoice lines
  quarantined when their invoice wasn't loaded (missing, or itself quarantined). The upstream script
  creates and connects to its own database; `load.sh` drops those three lines and runs the rest with
  `search_path = chinook`.
- **Three wrong Chinook transforms were each caught** (an inner join on genres, email lowercased but
  not trimmed, orphan lines loaded). All three failed at the per-chunk check, before the final
  check, so the planted rows reach the checks.
- **pagila-mongo is built from the pagila schema, not downloaded.** `build.py` (from the Dec 22
  `seed/pagila/to_mongo.py`) now streams both queries and inserts in batches instead of holding all
  payments in a dict, and writes with `MONGODB_ADMIN_URI` (milestone 1 turned on Mongo access
  control). Same documents as Dec 22: 599 customers, 15,998 payments, so the fixed expected values
  in its contract are unchanged.
- **demo-planted is a copy, kept honest by a test.** The bench reference copies `configs/demo.toml`
  (DDL paths changed), `tasks/demo.md`, the seed DDL and `tests/planted_bugs/correct.*`, so every
  reference folder is self-contained; `test_demo_planted_reference_matches_the_demo` fails if a copy
  drifts. It has no `fetch.sh` or `bad_rows.sql`: the generator is in the repo and its bad rows are
  generated (listed in `seed/source/02_seed.sql`).
- **Only demo-planted runs live in `make test`.** The other three need a download, so `make test`
  checks them statically and `make bench-reference` runs them; nothing is marked skip.
- **A failed load is left as it is.** `amigo abandon` only takes a loading run, and a failed run
  doesn't block the next load, so `check_reference.py` rejects only loads that reached the final
  check.

What broke:

- `.env` here has no `SOURCE_MONGODB_URI` (it predates milestone 1's `.env.example`), so the first
  pagila-mongo check stopped with "SOURCE_MONGODB_URI is not set". I passed the compose reader URI in
  the environment for the run and didn't edit `.env`.
- The untracked Dec 22 folder `seed/pagila/` (load script, dirty rows, Mongo builder, DDL) is
  superseded by `bench/` and is not committed. It is outside a scratch folder, so it was not deleted.

- Gate, at `AMIGO_SEED_SCALE=0.1`: ruff pass; `make test` 486 passed (4 min 24 s; 474 before plus
  the 12 new bench tests); `make test-ui` 18 passed; `make e2e` 113 passed (3.8 min); `go test ./...`
  ok (cached: no Go changes); mkdocs strict pass. No screens changed in this milestone.

### Milestone 2 follow-up

- `seed/pagila/` (untracked, Dec 22) was diffed against `bench/` before deleting it. Covered:
  target DDL and Mongo DDL (identical but for header comments), `dirty.sql` = `bad_rows.sql` (same
  17 changes), `to_mongo.py` = `build.py` (same documents and payment order; now streamed),
  `load_source.sh` = `pagila/load.sh` (now pinned by commit and SHA-256), `create_mongo_live.sh` =
  `live_schema`. `create_target_db.sh` made a separate `pagila` database with the same lockdown
  `seed/roles.sh` gives `amigo` (including the default-privileges grant to `amigo_reader`); bench
  uses `amigo` by decision (above). Nothing uncovered, so it was deleted.
- `.env` got the `SOURCE_MONGODB_URI` line from `.env.example` (the reader password there matches);
  the login checks as read-only on `pagila`.
- The nightly workflow now loads chinook and pagila-mongo (which loads pagila) after the API gate
  and runs `make bench-reference` on the full-size seed; its last step also stops MongoDB
  (`--profile mongo`). Not run on GitHub: nothing is pushed.

## Milestone 3: source profiler (no model)

Branch `pivot/m3-profiler`, from `pivot/m2-datasets`.

What was built:

- `amigo/profile/`: `postgres.py` (one aggregate scan per table in SQL, catalog keys and foreign keys,
  likely foreign keys by name and value overlap, orphan counts), `mongodb.py` (documents streamed in
  batches into per-path counters), `suggest.py` (suggested invariants), `__init__.py` (build, save and
  load; schema version 1). Reads only through `connect_source` (amigo_reader) and `MongoSource.connect`
  (the read-only URI); a test fails if the package mentions landing tables, a destination or a writer.
- `amigo profile [--config F] [--schema S ...] [--mongodb DB] [--json]`, `POST /api/profile`
  (operator; audited as `profiled` or `profile_failed`), `GET /api/profile[?name=]` (read).
- Admin setting `profile_top_values` (off by default; `amigo admin settings --profile-top-values`,
  `PUT /api/admin/settings`; audited). `feedback.profile_for_model` / `render_profile` remove top
  values for any endpoint that isn't internal, and drop the profile's timestamp and duration so the
  same source gives the same prompt text.
- Profiles are saved as `profiles/<kind>-<schemas or database>.json` in the project folder.
- `tests/test_profile.py`, 16 tests: the demo and Pagila profiles against SQL counts (row counts, NULL
  and empty emails, the 6 planted orphan payments, the demo's orphan orders), sampling (forced on
  Pagila's rental: flagged, repeatable, key checked on the whole table), the no-raw-values rule and its
  control, top values skipping tagged and personal columns, the feedback filter, MongoDB paths and type
  counts (mongomock, the shop seed), the build path through the MongoDB connector, storage, the CLI,
  the API with its audit entries, and the read-only boundary. Two endpoint rows were added to the
  permission matrix in `tests/test_api.py`.
- `docs/profile.md` (in the nav), a paragraph in `docs/security.md`, CLI and API reference regenerated.

Timing (the milestone gate): profiling full-size Pagila (Pagila has one size: 15 tables, 16,055
payments) took 0.19–0.22 s of profiling, 0.47–0.53 s for the whole `amigo profile --schema pagila`
command, over three runs. The demo at scale 0.1 (100,032 orders) took 0.34–0.40 s. The full-size demo
(1,000,000 orders, which crosses the sampling threshold) will be timed in the milestone 10 full-size
gate.

Decisions, with reasons:

- **No text min or max, only lengths.** The plan allows min and max for numbers and dates; for text
  those would be raw values, so a text column gets its length range plus counts of empty, padded,
  number-like and not-lowercase values instead. The last two tell a contract writer that a text
  column holds amounts, or that emails need `lower()`, without showing one.
- **How "no raw values" is tested.** The test takes every string in the profile, its words and runs
  of two and three words, leaves out numbers, dates and catalog names, and asks the source in SQL
  whether any text, enum or text-array column holds one of them (`= ANY(...)`), so no table comes
  into Python. The control test turns top values on and must find `PG-13` in `pagila.film.rating`.
- **Sampling:** above 200,000 rows, a `TABLESAMPLE BERNOULLI ... REPEATABLE` sample of about 100,000
  rows, so two profiles of the same data agree. Distinct counts then come from `pg_stats` when the
  table was analyzed. Row counts stay exact below 10 million rows (the planner's estimate above).
- **Key candidates are integer, uuid or key-named text columns** (`id`, `code`, `sku`, `number`...): on
  data alone, Pagila's `customer.last_name` and Chinook's `customer.address` are unique too, and they
  aren't keys.
- **A likely foreign key must point at the table its name names** (`film_id` to `film`, not to
  `film_category`, whose `film_id` is also unique), keyed on the same name or on `id`, with at least
  90% of distinct values found. On Pagila this finds `payment.customer_id` (6 orphans: payment is
  partitioned, so its foreign keys are on the partitions, not the parent the profile reads),
  `payment.staff_id`, `payment.rental_id`, and `customer.address_id` (the planted dropped foreign key).
  On Chinook, `invoice.customer_id` (3 orphans) and `invoice_line.invoice_id` (2).
- **Money-like columns:** numeric with scale 2 or `money`, or a numeric or always-number-like text
  column whose name has a money word as a part (`amount`, `price`, `total`, `cost`, `rate`...), never
  a key or an `_id`. First version matched substrings and flagged `payment_id` and `paid_at`.
- **Top values also skip columns whose names look personal** (email, phone, name, address, birth,
  card and so on), not only tagged ones: a profile can be taken before any column is tagged.
- **The setting lives with the install's other settings** (`separation_of_duties`, `reveal_roles`),
  set from the CLI and the API. The Admin page has no switch for it yet: adding one changes a screen,
  and the Review screen (milestone 5) is the next screen change.
- **`profiles/` is git-ignored**, in this repo and in `amigo init`'s template: a default profile is
  safe to commit, but one taken with top values on is not, and the file name doesn't say which.

What broke:

- The MongoDB connector read `SOURCE_MONGODB_URI` without loading the project's `.env`; it worked
  before only because every caller had imported `amigo.settings` first. `MongoSource.connect` now
  imports it.
- `amigo profile --schema legacy` first loaded the project config anyway: the CLI fills a `None`
  `--config` with the project default for every command. The profiler's option has its own `dest`.
- The first sampled query put the alias after `TABLESAMPLE` (a syntax error); the sampling test caught
  it, and the sample is now a subquery.
- Two API tests compared the whole settings response with a literal dict
  (`test_settings_cli_turns_separation_of_duties_off_and_is_audited_like_the_ui`,
  `test_reveal_roles_must_be_real_roles_and_only_an_admin_sets_them`). The response now also has
  `profile_top_values: false`, so that key was added to both expected dicts; they still compare the
  whole response exactly.
- Gate, at `AMIGO_SEED_SCALE=0.1`: ruff pass; `make test` 502 passed (4 min 22 s; 486 before, plus 16
  profiler tests); `make test-ui` 18 passed; `make e2e` 113 passed (3.8 min); `go test ./...` ok;
  mkdocs strict pass; `gen_reference.py --check` pass. The first `make test` had 2 failures (the two
  settings dicts above) and ruff 5 errors (import order, `check=` on `subprocess.run` in the new
  tests); both were fixed and `make test` rerun. No screens changed.

## Milestone 4: the drafter (branch `pivot/m4-drafter`)

CLAUDE.md first: the diff was shown and approved with five changes (the drafter's raw-value rule allows
only the min and max of columns that are neither tagged nor personal-looking; nothing under
`bench/reference/` reaches a prompt; only an approver removes a drafted sensitive tag, audited; the
personal-looking patterns live in `amigo/personal.py`; "(enforced from milestone 5)" goes once
milestone 5 lands). Then:

- **Stripped profile** in `feedback.profile_for_model(profile, internal, tagged)`: tagged columns go
  with name and type only to every endpoint; personal-looking columns too, for endpoints not marked
  `internal`; top values never go to those. Foreign keys, likely foreign keys and suggested invariants
  that touch a hidden column are dropped with it. `amigo/personal.py` holds the one pattern list, with
  a key exclusion (`address_id`, `customerId` are keys, not personal data; the first version stripped
  them). The profile docs now say "no text values": min and max of numbers and dates are real values.
- **`amigo/drafter/`**: builds the prompt through `feedback.render_draft_prompt`, calls the endpoint
  through `amigo/models/`, parses a JSON draft, moves each item's `why` aside, validates against
  `Config`, checks that the tables and keys it names exist, and forces a sensitive tag on any column
  that reads a tagged or personal-looking source column. On errors it sends them back once (field and
  message only) and tries once more. It does no file I/O and imports only `amigo/checker/config.py`
  from the checker. `amigo/drafts.py` gathers the inputs and writes the files; the CLI (`amigo draft`)
  and the API (`POST /api/drafts`, operator and up) use it, both audited.
- **Stub model**: `/draft/valid/`, `/draft/invalid/` and `/draft/retry/` routes serve
  `tests/fixtures/draft_demo.json` (as is, broken, or broken until the retry message arrives).
- **Tests** (`tests/test_drafter.py`, 16; 3 more in `test_profile.py`; 1 in `test_feedback.py`):
  a valid draft, one retry with errors only and a byte-identical prefix, refusal after two failures
  with the cost, the budget checked before each call, drafted tags as a floor, the import and no-file-I/O
  rules, no source value in a drafter prompt other than allowed min and max, no reference-contract
  expression or invariant in any prompt (four datasets), nothing in `amigo/` reading `bench/`, a drafted
  config's expressions never in the transform model's prompt, the CLI and API paths with their audit.

Decisions, with reasons:

- **`task.md` and the target DDL moved from `bench/reference/<d>/` to `bench/datasets/<d>/`.** The task
  description is exactly what the transform model is given, and the target DDL reaches every prompt
  as the target schema. Left under `reference/`, "nothing under `bench/reference/` reaches any prompt"
  would be false on day one. `reference/<d>/` now holds only `config.toml` and `transforms/`, and a
  test checks that.
- **Enum labels and CHECK-constraint literals count as schema, not source values**, in the drafter's
  leak test. They come from the catalog through `read_schema`, which the transform model already sees.
- **Row-count suggestions in the profile no longer carry SQL.** The leak test caught the profiler's
  `SELECT count(*) FROM pagila.customer`, which is word for word a Pagila reference invariant. A
  suggestion now says the table and its row count; the model writes the invariant.
- **The draft prompt's example expression** was `t.amount_cents / 100.0`, which is a reference mapping.
  The reference test caught it; the prompt now describes the rule in words.
- **The retry never echoes the failed draft.** It would put drafted mapping expressions in a prompt;
  a drafted config counts as a `configs/` file. The model gets its own prompt again and the errors.
- **The drafter has its own cost cap**: it may not import `amigo/agent/budget.py`. It checks the
  worst case (prompt at four characters a token, plus the full output allowance) before each call.
- **`POST /api/drafts` is synchronous.** A draft is one or two calls; the review screen may need it
  queued.
- **"name" is a personal-looking pattern**, so `category.name` and
  `language.name` lose their stats for non-internal endpoints. Over-stripping is the safe side.
- **Removing a drafted tag**: nothing can remove one yet (drafts are not editable through the API);
  milestone 5's review screen adds approver-only removal with an audit entry.

What broke at the gate: ruff flagged the `pagila` fixture import in `tests/test_drafter.py` as a
redefinition (F811, a pytest fixture used as a parameter) and one import order; marked and fixed.

Gate, at `AMIGO_SEED_SCALE=0.1`: ruff pass; `make test` 524 passed (4 min 24 s; 502 before, plus 22);
`make test-ui` 18 passed; `make e2e` 113 passed (3.6 min); `go test ./...` ok; mkdocs strict pass;
`gen_reference.py --check` pass. No screens changed.

Hosted-model Pagila draft (the milestone's comparison with the reference), 2026-12-22, approved at
$0.25 total, on `claude-sonnet-5-6` (same price as 5.5: $2 in, $10 out per million tokens), through a
scratch models file (no change to `configs/models.toml`), goal only:

> Migrate the Pagila DVD-rental database (source schema pagila) into the pagila_app schema, whose
> tables already exist in the target. Load every row that fits the target and quarantine the rows
> that don't, with a reason.

- One call: 27,765 input tokens, 8,192 output tokens, **$0.1374**, 48 s. `finish_reason` was `length`:
  the answer stopped at the endpoint's `max_output_tokens` (8,192) in the middle of the JSON. No draft,
  so there is nothing to compare with the reference yet.
- The budget check then refused the retry ($0.1374 spent plus a worst case of $0.1137 is over $0.25),
  as it should.

What the run showed, fixed on this branch with tests:

- **The cost estimate was low.** Four characters a token predicted about 15,800 input tokens; the
  prompt was 27,765 (2.3 characters a token: schema and profile JSON tokenizes densely). The worst
  case now uses two characters a token.
- **A cut-off answer was going to be retried.** The same prompt would be cut off again. A draft whose
  answer ends on `length` is now refused at once, saying to raise `max_output_tokens`.
- **The budget refusal dropped the validation errors** (`errors: []` in the audit). They are kept now.
- Each call's `finish_reason` is recorded in the draft's usage and audit entry.

Where the prompt goes: profile 39,000 characters (28,000 as compact JSON), source schema 12,600 (seven
of its 22 tables are `payment_p2022_*` partitions), target schema 3,100, instructions 2,900.

Second run, approved at $0.50 for one call plus a retry: `max_output_tokens` raised to 16,384 in the
scratch models file. One call: 27,765 input tokens, 9,689 output tokens, `finish_reason` `stop`,
**$0.1524**, 56 s. Valid on the first attempt: 6 tables, 15 invariants, 7 open questions. **Both runs:
$0.2898.**

Comparison with the hidden reference (`bench/reference/pagila/config.toml`, unchanged). The draft saw
the goal, the schemas and the stripped profile only:

| | Reference | Draft | Found |
| --- | --- | --- | --- |
| Tables (target name and source table) | 6 | 6, the same | 6 / 6 |
| Keys | 6 | 6, the same | 6 / 6 |
| Column mappings (non-key) | 29 | 29 | 25 the same expression, 2 the same check written differently (`active` as 0/1 instead of text, `created_on` with `to_char` instead of `::text`), 2 missing a rule |
| Quarantine rules | 2 | 2 | 2 / 2, the same condition (`orphan_customer` vs `orphan_customer_id` as the reason name) |
| Transformation rules | cents, lowercase email, empty strings to NULL, names in `initcap` | cents, lowercase email | 2 / 4 |
| Invariants | 14 | 15 | 7 / 14 |
| Sensitive tags | 4 | 13 | 4 / 4, plus 9 more |

- **Rules missed.** Empty `line2`, `postal_code` and `phone` to NULL: the draft keeps them and asks
  (open question 5). Names to `initcap`: nothing in the goal or the stripped profile says the target
  wants it (`first_name` and `last_name` are personal-looking, so their shape stats are cut).
- **Invariants found:** payment total (in dollars, the reference compares cents), payment count,
  payments' customers exist, customer count, active count (same SQL), rental count, rentals'
  customers exist. **Missed:** customers without an address kept with NULL fields, NULL email count,
  empty email count, emails lowercase, customers per country, no empty strings in addresses, no
  rental returned before it was rented. **Extra:** row counts for countries, cities and addresses,
  open rentals, three foreign-key checks (cities, addresses, customers' addresses), and payments whose
  rental was quarantined.
- **Tags:** the four reference tags (`addresses.line1`, `addresses.phone`, `customers.email`,
  `customers.address_line1`) are all there. The model also tagged `line2`, `district`, `postal_code`,
  `first_name`, `last_name`, `city`, `country`; Amigo forced two more, `countries.name` and
  `cities.name`, because their target column is called `name`, one of the personal-looking patterns.
  Over-tagging is the safe side but costs something: a table with tagged columns may only go to
  `internal` endpoints. The note Amigo adds to a forced tag said "personal-looking source column" for
  these, which was wrong (they read `country` and `city`); it now says which source column, or that
  the column's own name looks personal.
- **Open questions** were to the point: the two `active` flags, the 6 orphan payments' amounts, rentals
  returned before they were rented, email casing, empty strings, the tables with no target, and
  payments dated before the first rental.
- **Key columns** (`country_id`, ...) are not in the draft's column lists; the reference lists them.
  The checker matches rows on `key` either way.
- The `amount_cents` mapping is word for word the reference's (`s.amount` against
  `t.amount_cents / 100.0`). The prompt holds no reference expression (tested); it is the natural way
  to compare cents with dollars, and Pagila is a public dataset the model may know.

The draft, the scratch models file and the comparison script are in the session's scratch folder, not
the repo.

## Milestone 5: review, approve and lock (branch `pivot/m5-review`)

### What was done

- **Approval records** (`approvals` table in the state DB, `amigo/contracts.py`): SHA-256 of the
  config's bytes, of the parsed checker config, of the target DDL files it names, and of the task, with
  who approved, who requested the draft, how (`review`, `cli`, `tags`) and the answers.
- **Runs check the lock** at start (`RunRefused`, shown on New run and printed by `amigo run` and
  `amigo load`) and again on every resume against the run's snapshot. A resumed run whose contract no
  longer matches ends `FAILED` with `contract_not_approved`. The messages name the file, who approved it
  and when, and how to approve again.
- **Review screen** (`/contracts/:name`) and **Contracts page**: the draft as a diff against the current
  contract, grouped by table, each item with its `why`; accept, edit (a form) or remove each item; answer
  the open questions; edit the task. Save keeps edits, removals, answers and task; approve needs the
  approver role, a different user from the requester, every item decided, every question answered and a
  non-empty task, and the name retyped. API: `GET /api/drafts`, `GET/PUT/DELETE /api/drafts/{name}`,
  `POST /api/drafts/{name}/approve`; every action audited.
- **CLI**: `amigo contract approve NAME --user ...` (approver role, separation of duties, audited, via
  `cli`) and `amigo contract status`.
- **Setup** has five steps: Databases, Model, Describe (the draft form), Approve, First run. The Review
  screen has its own tour.
- CLAUDE.md: "(enforced from milestone 5)" removed from the approved-contract rule, as agreed in M4.
- Tests: `tests/test_contracts.py` (17), a parametrized agent test that no tool path reads or writes
  `configs/` or a draft (7 cases), permission-matrix rows for the five new routes, a verify test for
  orchestrated run ids, an `is_example` test; e2e `review.spec.ts` (goal to approved contract to dry run,
  the New run refusal, operator can't remove a drafted tag, the Review tour) and five new screens.
- Recording `docs/media/c-goal-to-cutover.{gif,mp4}` (`scripts/e2e_server.py --seed fresh`): a project
  fresh from `amigo init` with the target DDL in `ddl/`, nothing else. ada connects the three databases
  by host, port, user and password on Setup and tests the model; oscar writes the goal and drafts with
  the stub drafter, edits the orders quarantine rule, answers the question and saves; april accepts each
  item, removes the example table `amigo init` wrote, and approves; oscar runs a dry run and a full run;
  april approves the cutover; oscar verifies `target.app` with the run's quarantined rows.
  The recording takes 31 s. Then `amigo verify --run-id mig-...` from the project folder on the same target:
  8/8 checks passed, 2 s.

### Decisions

- **Evaluation runs skip approval** (`require_approval=False`, set by `amigo eval` and
  `scripts/eval_models.py` only) and are marked `evaluation` in the snapshot; `approve()` refuses to cut
  over a run without an approved contract in its snapshot. Model evaluations load into staging against
  hidden configs; asking a person to approve each would add nothing.
- **The target DDL is part of the hash.** A change to the DDL changes what a run builds, so it needs a
  new approval like a config change.
- **Admin tags**: adding a tag on the Admin page records a new approval (via `tags`), because a tag only
  hides more from the model; removing one leaves the contract unapproved.
- **Accept marks are per person and per session.** Edits, removals, answers and the task are saved; the
  approver accepts each item themselves, so an operator's pass can't stand in for the approver's.
- **Tags at save time.** An operator's save is refused only if it drops a tag the draft carries. A tag of
  the current contract that the draft lacks stays protected and is shown; only approving (approver
  role, audited as `sensitive_tag_removed`, stage `approval`) lets it go. The first version refused the
  operator's save in that case too, which blocked every draft over a tagged contract; the recording
  found it (the example config's `accounts.email`).
- **The diff base is the current contract file**, approved or not, and the header says which: "Changes
  to the approved contract (approved by X)" or "Changes to the current configs/X.toml, which isn't
  approved". Before, an unapproved file was called approved.
- **`amigo init`'s example config doesn't count as described.** Setup's Describe step was Done on a
  fresh project because the example loads. `amigo.project.is_example` compares with the template.
- **Verify takes the run id people see.** The quarantine table holds an orchestrated run's rows under its
  load's engine id (`run-...`), which the UI never shows, so verifying with `mig-...` failed
  `orders.row_count` and `orders.quarantine`. The API and `amigo verify` now look up the load id; the
  checker is unchanged. Found by the recording.
- **Switching the source there and back restores the file.** Setup's MongoDB switch rewrites
  `[source]`; switching back left `[source] kind = "postgres"`, so the file's hash no longer matched its
  approval and the e2e gate's New run stayed disabled. A switch to PostgreSQL now drops a `[source]`
  table that holds only the default. A real switch still needs a new approval: it changes what runs read.
- CLI drafts record `requested_by = "local-cli"`; separation of duties then compares with that name.
- Existing tests gained only approval setup (`tests/approved.py`): orchestrator, sabotage, MongoDB, API,
  engine (the killed `amigo load` subprocess gets a state DB with the demo approved). None was weakened.
  The API untagging test now expects the later run to be refused until re-approval, then passes.
- The e2e server uses private copies of `tasks/` too, so approvals hash files no other test changes.
- The recording's models file is kept outside the project's `configs/` (the stub is reachable only
  through test-only endpoint configs). The users are seeded rather than created on Setup.

### What broke

- `amigo contract approve --task` collided with the project defaults' `task`: renamed the dest.
- The Describe step hid the config error when a draft existed; it now always shows it.
- axe: a dropped item's button read "Keep" but was labelled "Accept X".
- The recording stalled three times: the operator's save (tags, above), Verify needs the operator role
  and a quarantine table before the run id field opens, and the verify run id (above).

### Timings (AMIGO_SEED_SCALE=0.1)

- `pytest` before the last fixes: 549 passed in 277 s.
- Recording c: 31 s. `amigo verify` on the cut-over target: 2 s.
- Gate: ruff clean; `make test` 552 passed (291 s); `make test-ui` 26 passed; `make e2e` 138 passed
  (4.5 min); `go test` ok; `mkdocs build --strict` ok; `gen_reference.py --check` ok.

### After review of the screenshots

- The full-page flow shots were taken while scrolled, so the sticky top bar was drawn over Discard, Save
  and Approve. They are now taken from the top.
- A new phone-width check (390 x 844) scrolls from the bottom to those buttons and asks what a tap at
  each one's centre hits. Without a fix it hit the top bar: `scrollIntoView` and keyboard focus put an
  element right under the sticky bar on a live page too. `html` now has `scroll-padding-top: 3.75rem`;
  the check passes, and fails again if the line is removed. Shot: `flow/contract-review-phone-buttons.png`.
- `scripts/convert_recordings.sh` keeps each README GIF under 5 MB (retrying at 6 fps / 80 colours, then
  5 fps / 64, and failing if still over) and takes recording names to convert only those.
  `c-goal-to-cutover.gif` is 4.9 MB at 8 fps / 96 colours.

## Milestone 6: target DDL draft, for an empty target (branch `pivot/m6-target-ddl`)

### What was done

- **Drafting.** `amigo/drafter/ddl.py` (pure, no file I/O) asks a model for `schema.sql`, `indexes.sql`
  and `constraints.sql` from an approved contract, with a reason per table and open questions. The
  prompt (`feedback.render_ddl_prompt`) holds the contract's tables as names, keys and column names
  (target column names are taken from `t.<col>` in the target expressions, never the expressions),
  the approved task, the approver's answers, an optional note, the source catalog and the profile
  through the same stripping as the contract drafter. Same loop as the contract drafter: one retry
  with the errors only, no retry of a cut-off answer, the cost checked before each call
  (`--max-cost`, default $1.00).
- **Checks.** A static allowlist per file (`CREATE TABLE`, `CREATE TYPE ... AS ENUM`, `CREATE [UNIQUE]
  INDEX`, `ALTER TABLE ... ADD/VALIDATE CONSTRAINT`, `COMMENT ON`), with a statement splitter that
  respects quotes and comments, no qualified names, no dollar quoting, and a list of forbidden words
  checked after referential actions are taken out. Then `engine/ddl.in_scratch_schema` builds the files
  in `amigo_ddl_scratch` on staging, with the staging write login, in a transaction that is always
  rolled back, and `drafts.compare_ddl` checks that exactly the contract's tables are created, each with
  its key as the primary key and every column.
- **Approval.** A contract approved before its DDL exists records `ddl_sha256 = "pending"`. The DDL is
  reviewed on its own screen (`/contracts/<name>/ddl`), saved (each save is checked again) and approved
  by an approver other than the requester (separation of duties), into a new `ddl_approvals` table.
  `contracts.require` needs both approvals with matching hashes; the run snapshot keeps the DDL's hash
  and approval id. API: `GET /api/ddl`, `POST/GET/PUT/DELETE /api/drafts/{name}/ddl`,
  `POST /api/drafts/{name}/ddl/approve`, all audited. CLI: `amigo draft-ddl`, `amigo contract approve
  --ddl` (the draft, or hand-written files at the config's paths).
- **Empty target.** `amigo draft` and `POST /api/drafts` accept a target with no tables and name
  `ddl/<name>/`. The agent's view of the target is built from the approved DDL in the scratch schema
  while the live schema has no tables. The first cutover renames `app_next` to `app` with no
  `app_prev`; a rollback of it is refused.
- **UI.** Contracts gains a Target DDL section (draft form or Review link); the DDL Review screen
  (three editors, what the contract needs, the checks' errors, approve dialog); the contracts list says
  when only the DDL waits; Setup's contract step links to the DDL; the run page's approve dialog no
  longer promises an `app_prev` that may not exist.
- **Tests.** `tests/test_target_ddl.py` (static check cases, hand-written DDL passes, no mapping or
  reference expressions in the prompt for the four datasets, stripped profile, byte-identical prefix on
  retry, refusal with cost, database comparison, API flow with lock, separation of duties, 409s, dry run
  needs both approvals, CLI) and `tests/test_empty_target.py` (agent view from the DDL equals the live
  one, a broken DDL leaves nothing, first cutover and refused rollback). Boundaries: `amigo.ddl_review`
  is a file-access module. e2e: `empty-target.spec.ts` repeats the milestone 5 flow into an empty
  target (contract, DDL, dry run, run, first cutover, refused rollback); the screens test covers the DDL
  Review screen and the Target DDL section in both themes and sizes, with axe.

### Decisions

- **The DDL is drafted after the contract is approved**, from the approved mapping, as the plan says.
  Drafting both at once would make the approver review tables whose columns may still change.
- **`pending` instead of a nullable column.** `approvals.ddl_sha256` is NOT NULL; a sentinel avoids a
  table rebuild of the SQLite state DB.
- **A separate `ddl_approvals` table**, so a DDL change needs a DDL approval only, and the contract's
  approval record stays as it was.
- **The scratch build is in the engine.** Only `amigo/engine/` may write the target; staging is used
  for the check, with the staging write login, and the transaction is always rolled back. The model
  never holds a connection.
- **The model doesn't see expressions.** Column names are enough to create the columns; types come from
  the source catalog and the person's note. This keeps the rule that no mapping expression from
  `configs/` reaches a prompt.
- **Open questions are shown, not required.** The approval records the files; the answer to a DDL
  question is an edit to them.
- **Rollback of a first cutover is refused, not recorded.** Cutover may update only
  `amigo_meta.runs.status`, so it can't mark a run as "first cutover"; it checks for `app_prev`
  instead and says why there is nothing to go back to.
- **The e2e flow empties the shared development target** (`scripts/e2e_target.py`) in its own
  Playwright project after the gate project, and resets it afterwards. A second server on another
  port would race the first one's seed on the same database.

### The allow-list, checked before the commit

Asked to confirm that the DDL check refuses `GRANT`, `REVOKE`, `DROP`, `ALTER ROLE`, `CREATE FUNCTION`
and anything outside the target schema. Those six were refused, but probing found three gaps, now
closed:

- A function call in a `DEFAULT`, `CHECK`, generated column or index expression passed
  (`nextval('other.seq')`, `current_setting(...)`, `pg_sleep(...)`), and would run with the write
  login on every insert. Only a list of plain built-ins may be called now.
- An object id cast (`'other.seq'::regclass`) names another schema inside a string: refused, with
  `PARTITION`.
- `COMMENT ON ROLE / DATABASE / SCHEMA` was allowed: a comment may now only be on a table, column, type,
  index or constraint (`COMMENT ON COLUMN table.column` is the one allowed dot).

Unqualified names can't leave the schema: the engine sets `search_path` to the shadow schema alone
(with `pg_catalog`, which Postgres refuses as a foreign key or partition parent). Tests: one per kind
(`GRANT`, `REVOKE`, `DROP`, role statements, `CREATE FUNCTION` and the like, disallowed calls, outside
the schema), each in every file, alone and after an allowed statement, plus what is still allowed and
every benchmark's hand-written DDL. Without the call check 8 tests fail; without the comment
restriction 5 do.

### What broke

- The forbidden-word list rejected `ON DELETE SET NULL` (`SET`): referential actions are now removed
  before the check; `LIKE` was dropped from the list.
- The demo's own constraints use `VALIDATE CONSTRAINT`: added to the allowlist.
- In my own test, the wrong-key fixture also broke the foreign key; that case now has no constraints
  file.
- The first flow shot was taken before the endpoint list loaded; the run page shot is now a viewport
  shot (the fixed approval bar covers a full-page one).
- The contracts list showed a contract waiting only for its DDL as "Not approved" with the lock's
  message, and a long message pushed the icon onto its own line.
- `tests/test_engine.py::test_discard_prev_needs_the_run_id_retyped` expects a rollback after
  `discard-prev` to say "does not exist". The new refusal message didn't; the message now says
  "app_prev does not exist, so there is nothing to swap back", and the engine test is unchanged.

### The gate: Chinook into an empty target (2026-12-22)

Approved by the user: up to $0.60 on `claude-sonnet-5-6` for the two drafts; transforms by local
`qwen2.5-coder:7b` (one dry run, default attempts), hand-written with `amigo load` if it fails. A scratch
project outside the repo (`~/amigo-pivot-scratch/chinook-m6`, from `amigo init`) with its own state DB,
an operator and an approver; the Claude key read from the repo's `.env` into the process environment
only, never written to a file. `bench/datasets/chinook/load.sh` (2.8 s), then `chinook_app` (and its
`_next` and `_prev`) dropped on target and staging.

- **Contract draft** (`amigo draft`, goal only, `--max-cost 0.40`): one attempt, 15,816 input and 13,697
  output tokens, **$0.1686**, 74 s. 11 tables, 25 invariants, 7 open questions; `target_ddl` names
  `ddl/chinook/`. The bad rows were handled: orphan invoices quarantined (`orphan_customer`), their
  lines and the lines of the missing invoice 9999 too (`no_loadable_invoice`).
- **Review** (through `amigo serve` and the API, as the approver, who didn't ask for the draft):
  `playlist_track` taken out with its four invariants (the model's own question: its `track_id` key
  isn't unique), the seven questions answered, approved. 10 tables. The over-tagging seen in milestone
  4 again: every bare `name` column (artist, genre, media type, playlist, track) is tagged as personal
  looking; the tags were kept (only an approver may remove them, and the transforms go to an internal
  endpoint anyway).
- **DDL draft** (`amigo draft-ddl`, note "ids bigint, money numeric(10,2), timestamps timestamptz",
  `--max-cost 0.40`): one attempt, 18,077 input and 2,914 output tokens, **$0.0653**, 16 s. 10 tables
  with primary keys, 9 indexes, 9 foreign keys; passed the static check and the scratch build first
  time. Read and approved unchanged (`amigo contract approve chinook --ddl`). **Paid total: $0.2339.**
- **qwen2.5-coder:7b dry run** (`mig-1053d6e44ad2`, masked, internal, 3 attempts): **FAILED,
  attempts_exhausted**, 14 min 35 s, 60,259 tokens, $0. Attempt 1 (5,281 tokens in, 127 s) wrote valid
  SQL for all ten tables; the sample passed for eight, then `invoice` failed `invoice.quarantine` and
  `invoice.row_count`: its statement filtered out the orphan invoices but never wrote them to
  `amigo_meta.rejected_rows`, so `invoice_line` never ran. Attempts 2 and 3 each used up the three
  malformed answers allowed: all six answers split the invoice transform into two statements,
  although the feedback said each time to put the quarantine write in the same statement as a
  data-modifying CTE. The same pattern as December's Pagila runs: once it settles on a shape, it
  resubmits it.
- **Hand-written transforms** for the drafted contract (one per table, kept in the scratch project;
  not the reference's, whose tables and columns differ): sample on staging verified (10 chunks,
  1.4 s); full load into the target loaded (10 chunks, 1.6 s); `amigo finalize` **60 of 60 checks
  passed** (0.5 s); `amigo cutover --user arlo`: `chinook_app_next` became `chinook_app`, the first
  live schema, with no `chinook_app_prev`. Rows: 275 artists, 59 customers, 412 invoices, 2,240 lines,
  3,503 tracks; quarantined: 3 invoices (`orphan_customer`), 9 lines (`no_loadable_invoice`), as
  planted.
- **Found by the run:** `amigo cutover` printed "the previous chinook_app is chinook_app_prev" after a
  first cutover, which kept nothing aside. It now says "the first chinook_app: the target had none,
  so there is no chinook_app_prev" (test: `test_the_cli_says_a_first_cutover_kept_nothing_aside`).

### Timings (AMIGO_SEED_SCALE=0.1)

- The empty-target e2e flow: 16 s.
- Gate before the allow-list work: ruff clean; `make test` 580 passed (307 s); `make e2e` 143 passed.
- Final gate: ruff clean; `make test` **703 passed** (299 s; the allow-list cases are parametrized per
  file); `make test-ui` 26 passed; `make e2e` **143 passed** (4.6 min); `go test` ok; `mkdocs build
  --strict` ok; `gen_reference.py --check` ok. One rerun of `make test` after two CLI tests caught the
  cutover message change (they stub the schema-name helper; the helper's signature was kept).

## Milestone 7: MigrationBench (branch `pivot/m7-bench`)

### Asked and decided before building

- **Tags versus hosted models.** Every reference contract tags 2-4 columns, and CLAUDE.md lets tables
  with tagged columns go only to `internal` endpoints, so no hosted model could have run the transform
  track (the orchestrator refuses at start). The user chose: `amigo bench` drops the tags in memory for
  a non-internal endpoint, on the bench datasets only (public or synthetic data), says so in the result
  file, and still grades tag recall against the real tags. CLAUDE.md gained that bullet (diff shown and
  approved first), with its test.
- **Second local model:** `llama3.1:8b` (4.9 GB download, approved).
- **Free tiers** (Groq, Gemini, OpenRouter) may run without a cost question; **transform track only**:
  Groq's free tier allows 8,000 tokens a minute, below any draft prompt (16,000-28,000 tokens), and
  Gemini's allows 20 requests a day.
- **Paid:** `claude-sonnet-5-6` only, both tracks, estimated $4.70 for 24 runs (at most $60 by the per-run
  caps); the runs stop at $7 so the user can be asked again.
- **3 runs** per dataset and track.

### Design

- `amigo/bench/` (packaged, so `amigo bench` works; the datasets stay in `bench/`): `datasets.py` (the
  four datasets' sources and the guarded tag drop, no file I/O, imported by the orchestrator),
  `__init__.py` (datasets, fingerprints, pass@k, failure kinds, summaries, the cost estimate),
  `compare.py` (draft versus reference), `runner.py` (one model, one dataset, one track, n runs, one
  result file). `bench/runner.py` is the plan's entry point and calls `amigo bench`.
- **Grading is stricter than `amigo eval`:** a transform run is an ordinary dry run (sample checks), and
  when it passes, its transforms are loaded **in full** into staging and checked against the hidden
  reference (every check, indexes and foreign keys), then the load is rejected. A sample can pass while
  the full table doesn't.
- **e2e goal = the dataset's `task.md`**, the same text the transform track gets: the drafter turns the
  written rules into a contract. The drafter gets no existing tags (the reference's would leak), the
  profile without top values, and the dataset's target DDL. The draft is written to a temporary folder
  and kept in the result file.
- **Quarantine rules compared by the rows they pick** (Postgres sources): both conditions run once on the
  source as `amigo_reader` with a 20 s timeout; only a count and an md5 of the keys come back. Invariants
  match on the same target tables and the same expected value. On MongoDB a rule counts when present.
- **Fairness settings in `amigo/bench/__init__.py`:** 3 attempts, temperature 0.2, seed = run number,
  budgets 400,000 tokens / $2.00 / one hour per run, $1.00 per draft, policy `masked`. Each run gets a
  models file with only its endpoint and these budgets, so a project's own budgets don't change results.
  Endpoints gained optional `temperature` and `seed` (sent only when set).
- Result files record the dataset's fingerprint (SHA-256 over its files and its reference) and, for
  `demo-planted`, `AMIGO_SEED_SCALE` (the files don't pin generated data).
- **Found while building:** the drafters never checked that a prompt fits. Ollama cuts a prompt longer
  than its context without saying so, so a 16K local model would have drafted from a truncated prompt.
  The drafters now refuse a prompt (worst case two characters a token) that, with the longest answer,
  doesn't fit the context window, or that is over the endpoint's tokens-per-minute limit.
- `tests/test_drafter.py::test_nothing_in_amigo_reads_bench_reference` asserted that no file in `amigo/`
  contains the word "bench". The runner has to read the references to grade, so the test now pins where
  bench may appear: never in the agent, drafter, checker, models or feedback code; outside
  `amigo/bench/` only in the CLI's bench command and the orchestrator's guarded tag drop (whose module
  reads no file). That no reference expression reaches a prompt is tested end to end in
  `tests/test_bench.py` (both tracks, prompts captured).

### Before the gate runs

- `make bench-load` (8 s) and the reference checks at scale 0.1: demo-planted 14/14, pagila 37/37,
  chinook 38/38, pagila-mongo 16/16.
- Smoke run, qwen2.5-coder:7b, demo-planted, transform, 1 run: failed (`customers.content_hash` on all
  three attempts), 9,177 tokens, 149 s.

### Gate runs

**claude-sonnet-5-6** (external, `accepts_temperature = false`: the API refuses `temperature` for this
model with HTTP 400 and accepts `seed`, so its result files record temperature as null).

- First attempt: HTTP 400 on every call because of `temperature`; the result files were deleted and the
  endpoint flag added.
- All four datasets, both tracks, 3 runs each, $2.2476. Transform 3/3 on every dataset. E2E:
  demo-planted 2/3 (one hash failure), chinook 3/3, pagila 3/3, pagila-mongo 0/3, every draft invalid
  ("a MongoDB table needs target_key", "invariants with a source query need a Postgres source").
- **Harness gap, not the model:** the drafter's system prompt described only Postgres contracts. It never
  mentioned `target_key`, `rows`, document paths or expected-only invariants, so no model could draft a
  valid MongoDB contract except by guessing. Fixed by `DRAFT_MONGODB`, rules added to the system prompt
  only when the source is MongoDB. A Postgres prompt is byte-for-byte what it was, so the other Claude
  results stand. Test: `test_the_mongodb_rules_go_only_to_a_mongodb_draft`.
- First rerun ($0.5122): drafts valid, transforms failed `payments.row_count` on all 3 attempts in all 3
  runs. The added prompt line was wrong: it told the model to set `expected_ratio` to the elements per
  document, but a `rows` table already counts one source row per element, so the check expected 26.7×
  the rows. Prompt corrected ("leave expected_ratio out"); result moved out of `bench/results/`.
- Second rerun ($0.2333): pagila-mongo e2e 3/3, one attempt each, one draft call each; invariants
  found 6 of 9, sensitive-tag recall 2/2 (precision 2/7: it also tagged first and last name, postal code, city and country, which the reference doesn't; the drafter forces tags on names and postal code because they look personal (amigo/personal.py); city and country were the model's choice).
- Claude spend in M7: $2.9931 in all. The 24 runs kept in `bench/results/` cost $2.0419.

### Local models and the wrap-up (2026-12-23)

- **qwen2.5-coder:7b** (local-ollama), both tracks, all four datasets, about 1 h 30 min. Transform:
  chinook 2/3, the others 0/3 (SQL errors and content hashes). E2e: demo-planted and pagila-mongo
  0/3 (invalid drafts); chinook and pagila not run, because the drafting prompt and the longest answer
  don't fit the 16K context Ollama is run with.
- The first chinook and pagila e2e files for qwen recorded `draft_invalid` with no reason: the runner
  dropped the drafter's refusal message. Fixed (the drafter's errors now carry a kind, and the result
  keeps the message); both pairs were rerun in under a second each and the first files moved to
  `bench/results/invalid/`.
- The session running the bench ended while llama3.1:8b had just started; the chain was restarted.
- **llama3.1:8b** (local-llama), stopped by the user's decision after the chinook transform track
  (plus chinook e2e, which was not run: 16K context limit). Transform: demo-planted 0/3, chinook 0/3.
  Its demo-planted e2e pair crashed on run 3: the draft passed validation with an expression Postgres
  rejects (`syntax error at or near "["`), the uncaught error ended the pair, and its sample load was
  left `loading` on staging, which made every later demo-planted sample fail with no check named. The
  stuck runs were abandoned through `engine.abandon`. The bench now records `draft_sql_error` and
  releases the load (test added). The orchestrator itself still lets such an error escape a run; that is
  a next step, not fixed here.
- **Counting rules (user's decision):** a model too slow to answer within the timeout fails (`timeout`);
  a drafting prompt that doesn't fit the context is "not run" (`draft_too_large`) and counted for
  neither side. `sql_error`, `missing_table` and `engine_error` are now named instead of `other`.
  Existing result files were amended in place (each lists what changed under `amended`).
- **Prompt hashes:** every result file records the SHA-256 of the drafter's system prompt and of the
  transform agent's system prompt with its tool definitions (`prompts`). Added to the existing files
  after the fact; neither prompt changed between those runs and the amendment.
- **Discarded runs** (`bench/results/invalid/`, with a README): Claude pagila-mongo e2e twice ($0.4391
  and $0.5122, bench prompt faults) and qwen chinook and pagila e2e ($0, lost refusal reason).
- **Not done (user's decision, wrapping up for 0.3.0):** the free-tier models, the rest of llama, and the
  clean-clone rerun. Listed as next steps in `bench/README.md`. The M7 gate's "at least six models" is
  not met: three models ran, one of them hosted.

### Release 0.3.0: security review (2026-12-23)

- **Fixed: the target DDL allow-list could be bypassed** with an `E'\''` string, and the engine ran each
  DDL file's text as one query. Now parsed with pglast and run one statement at a time over the extended
  protocol, on every path; invariant and bench comparison queries too. Tests in
  `tests/test_target_ddl.py` and `tests/test_one_statement.py`.
- **Fixed: profiles held the min and max of tagged number and date columns,** and `GET /api/profile`
  returned them to any role. The profiler now computes nothing from a tagged column, and the profile
  endpoints cut tagged columns from older saved profiles. Test:
  `tests/test_api.py::test_no_profile_response_holds_a_value_of_a_tagged_column`.

### Next steps

- **Tagged-column detection gap** (from the 0.3.0 security review, judged not exploitable: only a trusted
  contract author can cause it). `amigo/profile/__init__.py: hidden_columns` and the drafter's
  `_source_columns` find a tagged column's source columns with `\bs\.(\w+)`. That misses a quoted
  identifier (`s."Company"`) and attributes a column read through a subquery to the wrong table, so
  such a column's stats are treated as untagged (and reach an endpoint not marked `internal` when its
  name doesn't look personal). Fix: match quoted identifiers, and fail closed on an expression the
  pattern can't resolve (hide every column it names), with a test for both shapes.
- MigrationBench: the free-tier models, the rest of llama3.1:8b, the clean-clone rerun, more hosted
  models (see `bench/README.md`).
- Approve hand-written contracts from the UI and API. Today the Review screen and
  `POST /api/drafts/{name}/approve` approve only drafts, and a contract written by hand is approved with
  `amigo contract approve`. The API gate (`scripts/check_api.sh`) approves the demo contract that way.

