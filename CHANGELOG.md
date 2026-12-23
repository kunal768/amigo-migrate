# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-23

A model now drafts the whole migration contract from your goal, the two schemas and a profile of the
source; a person reviews and approves it; Amigo's checker proves the result. Runs refuse a contract
that isn't approved. Amigo can also draft the target DDL for an empty target, and ships MigrationBench,
an open benchmark with four datasets and hidden reference contracts, with preliminary results.

### Before you upgrade

- **The compose `mongo` service runs with access control.** A fresh volume gets `amigo_reader` (read
  only) and `amigo_admin` (for `scripts/seed_mongo.py`, through the new `MONGODB_ADMIN_URI`).
  **If you already have a `mongo` volume**, it has no users, and Amigo now refuses it: add the two users
  and keep your documents, or start fresh, as [docs/mongodb.md](docs/mongodb.md#a-compose-mongodb-volume-from-before-access-control)
  shows. Point `SOURCE_MONGODB_URI` at `amigo_reader` afterwards.
- **Existing projects must approve their contract once.** Runs now refuse a config or task whose hash
  doesn't match its approval: run `amigo contract approve <name> --user <approver>` before the next run
  (see *Changed* below).

### Changed

- The approve dialog on the run page no longer says a live schema is kept when there is none.
- **Runs refuse a contract that isn't approved.** `amigo run`, `amigo load`, New run and
  `POST /api/runs` refuse a config or task whose hash doesn't match its approval, and say why. A run
  resumed after its contract changed stops as `FAILED` (`contract_not_approved`). **Existing projects:**
  approve your config once with `amigo contract approve <name> --user <approver>` before the next run.
  Model evaluations run without an approval and can't be cut over.
- **Verify takes an Amigo run's id.** Given `mig-...` with `amigo_meta.rejected_rows`, the Verify page,
  `POST /api/verifications` and `amigo verify --run-id` look up the id the run's load stored its
  quarantined rows under. Before, only that internal id worked, and the UI never showed it.
- Switching the source to MongoDB and back on Setup now restores the config file exactly (a `[source]`
  table with only the default is dropped), so its approval matches again.
- **A MongoDB source must prove it is read-only.** The Test button on the Source card, and every run
  start, now ask the server (`connectionStatus` with `showPrivileges`) what the login may do, and refuse
  one that can write to the source database (`readWrite`, `dbOwner`, `root`, or any privilege to insert,
  update, remove, create or drop) and a server without access control. Before, the test only connected.
- A quarantine rule that comes out NULL (a comparison with a NULL column) now means "load the row", in
  both checkers. Before, such a row counted as neither loaded nor quarantined, and a correct transform
  failed `content_hash`.
- New run starts as a dry run until the project has had a run.
- The CLI prints a connection, config or refusal error as one line with a hint; `--debug` or
  `AMIGO_DEBUG=1` shows the traceback.
- **`amigo cutover` checks who approves.** It used to record whatever name `--approved-by` gave. Now you
  sign in as an Amigo user (`--user`, with a password prompt or `--password-env`) who has the approver
  role; separation of duties applies to orchestrated runs; the approval or refusal is audited as on the
  run page. `--approved-by` still works, as another name for `--user`: the user signs in and is checked.
  It now also approves an orchestrated run (`mig-...`), not only an `amigo load`.

### Added

- **MigrationBench runner: `amigo bench --model <endpoint>`** (and `bench/runner.py`). Two tracks on the
  four bench datasets: *transform* (the hidden reference contract is given, the model writes transforms)
  and *e2e* (the model drafts the contract from the goal, then a separate transform run writes the
  transforms). A run passes when its transforms, loaded in full into staging, pass every check of the
  hidden reference. Measures pass@1, pass@3, attempts, tokens, cost, wall time and failure kinds; the
  e2e track also scores the draft against the reference (tables, keys, quarantine rules, invariants,
  sensitive tags). The same attempts, budgets, temperature and seeds for every model; one result file
  per model, dataset and track in `bench/results/`, with the dataset's fingerprint. See
  [bench/README.md](bench/README.md).
- Endpoints take optional `temperature` and `seed`, sent only when set.
- MigrationBench result files record the SHA-256 of the drafting and transform prompts. A drafting
  prompt too large for the endpoint's context is "not run", a timeout is a failure, and a draft whose SQL
  doesn't run on the source fails the run (`draft_sql_error`) instead of stopping the bench.
  Preliminary results for three models are in [bench/README.md](bench/README.md).
- The drafter is told the rules of a MongoDB contract (`_id` keys, `target_key`, document paths, `rows`
  for an array fanned out into rows, invariants with `expected` only) when the source is MongoDB. Before
  this, no model could draft a valid contract for a MongoDB source. A Postgres draft's prompt is unchanged.
- The drafter refuses a prompt that, with the longest answer, doesn't fit the endpoint's context window
  or its tokens-per-minute limit, instead of letting a local server cut it short.
- **A target DDL for an empty target.** When the target has no tables, a drafted contract names
  `ddl/<name>/`, and after the contract is approved a model drafts the `CREATE TABLE`, index and
  constraint statements from it (`amigo draft-ddl <name>`, or **Draft the DDL** on the Contracts page;
  `POST /api/drafts/{name}/ddl`). The model sees the contract's table and column names, never its
  mappings. The draft is checked against an allowlist of statements and built in a rolled-back scratch
  schema on staging, then reviewed on its own screen and approved separately by an approver
  (`POST /api/drafts/{name}/ddl/approve`, `amigo contract approve <name> --ddl`, audited as
  `ddl_approved`). A run needs both approvals. See [docs/target-ddl.md](docs/target-ddl.md).
- The first cutover into a target with no live schema renames `app_next` to `app`; rolling it back is
  refused, since there is no `app_prev`.

- **Review, approve and lock a contract.** A **Contracts** page and a **Review** screen show a draft as a
  diff against the approved contract, grouped by table, with the model's reason for each item. A person
  accepts, edits or removes each item, answers the open questions and edits the task; a second person
  with the approver role approves (`GET/PUT/DELETE /api/drafts/{name}`, `POST /api/drafts/{name}/approve`,
  all audited). Approval writes `configs/<name>.toml` and `tasks/<name>.md` and records the SHA-256 of
  the config, the parsed checker config, the target DDL and the task. `amigo contract approve` and
  `amigo contract status` do the same from the command line. See [docs/review.md](docs/review.md).
- Setup's checklist gains **Describe the migration** and **Review and approve the contract**; the Review
  screen has its own tour.
- **`amigo draft --goal "..."`** and **`POST /api/drafts`** (operator and up, audited): a model drafts
  the whole contract from the source schema, the target schema, the source profile and a goal. It
  writes `configs/<name>.draft.toml` (every item with a one-line `why`, plus open questions) and
  `tasks/<name>.draft.md`. The draft is validated against the checker's config model; on errors the
  model gets them back once and one more try. Columns that read tagged or personal-looking source
  columns are always tagged. Tokens and cost are recorded; `--max-cost` (default $2.00) caps it. See
  [docs/drafting.md](docs/drafting.md).
- **A stripped profile for endpoints not marked `internal`**: tagged and personal-looking columns go
  with name and type only, and top values not at all. Tagged columns are stripped for every endpoint.
  The personal-looking name patterns now live in one place, `amigo/personal.py`.
- **Switch the source between PostgreSQL and MongoDB on the Setup page** (`PUT /api/setup/source`,
  admin only, audited). Only the `[source]` table of the checker config changes; switching clears the
  saved source login.
- **`amigo reject <run_id>`**: the run page's Reject from the command line, for an orchestrated run or a
  verified `amigo load`. You sign in as an Amigo user with the approver role, separation of duties
  applies, and the rejection is audited the same way. A verified load is no longer stuck: before, only
  a cutover could clear it.
- The run page shows tokens and cost while a run is going, not only at the end.
- **`amigo profile`** (and `POST /api/profile`, `GET /api/profile`): profiles the source through its
  read-only login, with no model: row counts, NULL rates, distinct counts, min and max of numbers and
  dates, text lengths and shapes, key candidates, catalog and likely foreign keys with orphan counts,
  MongoDB field paths with type counts, and suggested invariants. Large tables are sampled and say so.
  No text values by default (the min and max of numbers and dates are real values). Top values only
  when an admin turns on `profile-top-values`. Before a profile reaches a model, tagged columns are cut
  to name and type; for non-internal endpoints personal-looking columns are too, and top values are
  removed.
  Saved in the project's `profiles/` folder ([docs/profile.md](docs/profile.md)).
- **MigrationBench datasets** (`bench/`): demo-planted, Pagila, Chinook and a MongoDB collection
  built from Pagila, each loaded into the compose databases with one command (`make bench-load`;
  downloads pinned by commit and SHA-256, upstream data not committed), with planted bad rows and a
  hidden reference contract whose hand-written transforms pass every check (`make bench-reference`).
  Each dataset's task description and target DDL live under `bench/datasets/<name>/`; `bench/reference/`
  holds only the answer key (checker config and transforms), and nothing in it reaches a prompt.

### Fixed

- **Security: a profile showed the min and max of tagged number and date columns.** `GET /api/profile`
  returned them to any role, and `POST /api/profile` to operators. The profiler now computes nothing from
  a tagged column (name and type only), and both endpoints cut tagged columns, by every contract's tags,
  from a profile saved before the tag.
- **Security: a target DDL could hide statements from its check.** The allow-list read `E'\''` as an
  unfinished string, so statements after it (a `COMMIT`, then `DROP` or `GRANT`) passed the check, and
  the engine ran the file's whole text as one query: an operator saving a DDL draft, or a model drafting
  one, could run SQL with the staging write login before anyone approved it. The check now reads the
  files with Postgres's own parser (pglast) and refuses transaction control; the engine runs exactly the
  parsed statements, one call each over the extended protocol, on every path; and the scratch build
  stops, and drops its schema, if a statement ever ended its transaction. Invariant queries and the
  bench's comparison queries are also sent one statement at a time.
- The Setup page overflowed on a phone, and its "Done" badge failed colour contrast in light mode.

## [0.2.0] - 2026-12-22

Amigo is now something you can install and point at your own databases: a
pip package and a container image, `amigo init`, and reference docs. It can
check a migration another tool made (verify mode), read MongoDB as well as
Postgres, run Python transforms in a sandbox, measure models with
`amigo eval`, and check its own checker with a second implementation in Go.

### Added

- **Set up from the browser.** A Setup page connects the databases (with a
  Test button that refuses a "read-only" role that can write), chooses and
  tests the model, adds models from presets with their API keys, and shows
  the checker config's tables or its error. Connections and keys go to the
  project's `.env` and are never shown again. Until setup is done, the Runs
  page shows a checklist, New run stays off with the reason, and the server
  answers a run request with what's missing instead of an error. A short
  guided tour, replayable from Help, shows where everything is (#54).
- **A front page that explains Amigo**: what it does, why, how a run works
  and what keeps the result safe, with larger type (#54).
- **A Go version of the checker** (`checker-go/`, `amigo-check`). It reads
  the same checker config and writes the same report as `amigo verify`, on
  read-only connections. A test runs both on the correct transforms and on
  every planted bug and requires the reports to match check by check,
  including messages, hashes, sample rows and quarantine keys. Releases
  attach Linux and macOS binaries (#10).
- **MongoDB sources, and a connector interface.** Everything the engine and
  the checker need from a source now goes through `amigo/connectors/`;
  Postgres sources behave as before. A MongoDB collection keyed on an
  integer `_id` lands as `amigo_landing.<collection> (_id, doc jsonb)` for
  SQL transforms and as dicts for Python ones, and one collection can fan
  out into several tables (`rows = "items"`). The checker reads the
  documents from MongoDB through document paths and compares counts and
  hashes per chunk and per table, with sample rows on failure. Demo:
  `configs/shop_mongo.toml` with `scripts/seed_mongo.py` (nested arrays,
  missing fields, mixed types). `pip install "amigo-migrate[mongodb]"`;
  docs/mongodb.md (#3).
- **Python transforms in a Docker sandbox.** A table whose checker config
  sets `transform_languages = ["sql", "python"]` can be transformed by a
  Python function, `transform(rows)`, that yields target rows or
  `reject(key, reason)`. Each chunk runs in a new container with no network,
  a read-only filesystem, no capabilities, a non-root user and limits on
  memory, CPU, processes and time. Rows stream in and out as JSON lines and
  load with `COPY`; the checker checks the result like any SQL transform.
  The agent is offered Python only for tables that allow it
  (docs/python-transforms.md) (#4).
- **Revealing tagged values, one sample row at a time.** An admin can allow
  chosen roles to reveal the raw values of tagged columns in a failing sample
  row (Admin > Settings, or `amigo admin settings --reveal-roles`). Off by
  default. Each reveal is a separate request, recorded in the audit log with
  the user, role, table, columns, check and key, never the values; refusals
  are recorded too. Revealed values never reach a model, and every other
  response is unchanged (#11).
- **`amigo eval`: an evaluation suite for model endpoints.** Runs one
  endpoint against `evals/demo.toml` (the demo migration from scratch, and a
  repair of each of the seven planted bugs), several times per task, as dry
  runs on staging. Reports pass rate, first-try passes, attempts, tokens, cost
  and time per task, in a stable JSON format (`amigo-eval/1`). A paid endpoint
  shows the expected cost and asks first. Results are kept in the state
  database and shown on a new Evals page (`GET /api/evaluations`). A run can
  now start from a given first attempt, which repair tasks use (#5).
- **Package and container image.** `pip install amigo-migrate` installs
  the CLI and server with the web UI inside the wheel, and a release
  publishes the package to PyPI and an image to
  `ghcr.io/kunal768/amigo-migrate` that runs as a non-root user with the
  project at `/project` and state in `/data`. CI builds the wheel and the
  image on every pull request and checks that the installed package serves
  the UI and creates a project (#2). There is no sign-up: on a new install
  the UI shows a setup screen that creates the first admin, with every role,
  from a one-time code that `amigo serve` prints (`GET`/`POST /api/setup`).
  The code is hashed, works once, changes on every restart and is throttled
  like a sign-in. `amigo admin create-user` still works without a browser.
  Signed out, the app opens on a front page with the logo, what Amigo does,
  and buttons to sign in (or set up) and to read the new
  [getting-started guide](docs/getting-started.md), which also explains that
  accounts are made once per install and where they are kept.
- **Reference docs generated from the code.** `docs/reference/` lists every
  CLI command and option, every API route with the permission it needs, and
  each role's permissions. CI fails when they are out of date (#2).
- **Projects and `amigo init`.** Amigo now works from a project folder
  (`AMIGO_PROJECT`, or the nearest folder with an `amigo.toml`) instead of
  this checkout: `.env`, `configs/`, `tasks/` and the state database come
  from there, and `--config` and `--task` default to the project's.
  `amigo init <folder>` creates one with a documented checker config, model
  endpoints, a task, DDL files and a `.env` template. `docs/config.md` is the
  reference for every file and setting (#2).
- **`live_schema`** in the checker config names the schema applications
  read (default `app`). Cutover, rollback and the agent's view of the target
  use it, with `<live_schema>_prev` for the replaced schema, instead of the
  fixed `app` and `app_prev`; the source schema comes from the tables'
  `source_table` instead of the fixed `legacy`.
- **Verify mode in the web UI and API.** A Verify page where an operator
  starts a verification on the server's own read connections, watches the
  chunk grid fill in, and reads the checks with sample rows, tagged values
  described. `POST /api/verifications`, `GET /api/verifications` and
  `GET /api/verifications/{id}`; each start is audited (#1).
- **`sample = "referenced"`** for a parent table in the checker config, with
  `referenced_by` naming the child tables and columns. A sample run then
  loads only the parent rows that the sampled child chunks point at, skips
  parent chunks with none, and the checker compares exactly those rows with
  the source. The filter is stored with the run, so a resume uses the same
  rows (#8).
- **A resumed run remembers its earlier attempts.** When a run is resumed
  after the process stopped, the agent gets back every finished attempt from
  the event log, compacted to the summary a long live run sends (the SQL it
  submitted and the checks that failed), so the model doesn't repeat a
  mistake it already made. The timeline shows a "Resumed with earlier
  attempts" entry (#9).
- **`amigo prune --older-than <age>`** deletes the quarantined rows and chunk
  ledger rows of runs that failed, were abandoned, rejected, rolled back or
  cut over longer ago than the given age, so `amigo_meta` stops growing
  without limit. Runs that are loading, loaded or waiting for approval are
  never touched, each run's own row and report are kept, `--dry-run` shows
  what would go, and every prune is in the audit log (#6).
- **`amigo verify`** (verify mode, from the command line). Runs the checker
  against a target that another tool loaded, with no agent and no engine, and
  prints the same report as the pipeline. Both roles must be read-only, which
  is checked against the database's own privileges before any check runs.
  `--quarantine-table` names where the other tool put rows it set aside. Exit
  code 0, 1 or 2 for passed, failed or refused. See `docs/verify.md` (#1).
- **Contributing and CI.** A lint job (Ruff, oxlint, the TypeScript check and
  the shell scripts), the API gate on every push, a nightly run of the whole
  suite and both gates on the full-size seed, pull request and issue
  templates, CODEOWNERS and Dependabot. `scripts/check_api.sh` now takes its
  expected sizes from the source, so it passes at any seed scale.
  A release can be rehearsed on TestPyPI by running the release workflow
  by hand; CONTRIBUTING.md has the release steps. The package supports
  Python 3.12 and later, with CI running the Python suite on 3.13 and 3.14
  too, and its PyPI page links to GitHub for docs and images.
- **`tool_call_format = "text_json"`** (per endpoint, default `native`). For
  models that write tool calls as JSON in the reply text, such as
  `qwen2.5-coder:7b` through Ollama, the adapter parses
  `{"name": ..., "arguments": ...}` out of the text, and the calls are
  validated the same way as native ones. `model_call` events record
  `tool_calls_from_text`, the admin page can set it, and the
  `tool_calls_as_text` failure reason now names it (#7).
- **Rate-limit handling.** HTTP 429 and 503 responses are retried with
  exponential backoff and jitter, honouring `Retry-After`, a retry delay in the
  error body, and `x-ratelimit-reset-*` headers. Retries are not malformed
  calls or failed attempts, but their waits count toward the run's wall-clock
  budget, and each one is recorded as a `model_retry` event (provider, status,
  wait). A request larger than the endpoint's per-minute token limit fails the
  attempt with `request_too_large` instead of being retried; a used-up daily
  quota fails the run with `quota_exhausted`.
- **Endpoint settings** `tokens_per_minute` (keeps prompts under 7/8 of it, so
  compaction comes first), `min_request_interval_s` (pacing) and
  `max_rate_limit_retries`.
- **Hosted endpoints** in `configs/models.toml`, all `external`: three Groq
  models and Gemini 4 Hydrogen (free tiers), and Claude Sonnet 5.5 (paid, key
  in `AMIGO_CLAUDE_KEY`).
- `scripts/eval_models.py`: a small, resumable model evaluation of dry runs.
- **Model evaluation results** in `docs/evaluation.md` and a README "Model
  results" section.

### Fixed

- **A read-only login that could write was only caught once.** After the
  Setup page's Test refused a "read-only" source login (the Pagila sample
  database's dump lets every role create in `public`), the checklist still
  said the databases were done, and runs didn't check again. The checklist
  now goes by the last Test of each saved connection and shows what failed,
  and every run and verification checks the read-only logins at the start
  and refuses one that can write. Found while testing on real data.
- **New run showed 0 rows for a partitioned source table.** The estimate
  now adds up the table's partitions.
- **Saving an endpoint on the Admin page always failed** with "unknown
  endpoint field(s)". The page sends back every field it reads, and the rate-limit
  fields added with the hosted endpoints weren't on the API's list of editable
  fields. They are now editable, the page sends only the fields that changed,
  a field set to null goes back to its default, and `stub` is neither shown
  nor accepted.
- **The agent was shown the wrong target schema.** The prompt showed the live
  schema `app` with the bare type `order_status`, but transforms write into
  `app_next`, where neither `order_status` nor `app.order_status` resolves.
  The target schema is now shown as `app_next`, with every type and
  foreign-key target qualified (`app_next.order_status`,
  `REFERENCES app_next.customers(id)`). A regression test type-checks a
  transform written only from what the prompt shows.
- **Per-minute 429s worded "request too large" were not retried.** Groq's
  output-tokens-per-minute 429 failed the attempt as `request_too_large`.
  Only a request larger than the whole per-minute limit now fails without a
  retry. HTTP 503 has its own retry cap and backoff
  (`max_unavailable_retries`, `unavailable_backoff_s`).
- **A tool call the endpoint rejected ended the attempt.** HTTP 400
  `tool_use_failed` now counts as one malformed call, and the attempt goes on.
- **Provider error text reached prompts and run details.** Errors are now a
  category and an HTTP status; the provider's body (which can carry an
  organization ID or billing links) never leaves `amigo/models/`.
- **SQL error feedback didn't say where the error was.** It now gives the line
  number and that line of the model's own SQL, and Postgres's HINT (masked
  like any other value). DETAIL, which can quote a whole row, is still
  removed. The API and UI still show the first line only.
- **Names and values in SQL errors were told apart by their shape.** A
  quoted name with a dot (`amigo_landing.customers`) was masked like data, and
  a lowercase one-word value (`"jose"`) was shown as if it were a name. Quoted
  text in an error is now shown only if it exactly matches a name from the
  run's catalog (schema, table, column, type or constraint, bare or
  qualified, for the source, `app_next` and `amigo_landing`) or a name the
  model wrote in its own SQL (outside strings and comments). Everything else
  is masked. The API does the same with the names in the run's config.
- **The cost budget was checked only after it was crossed.** A run's last
  call could take it over `max_cost_usd`. Each call is now refused before it
  is made if its worst case (the prompt plus the endpoint's full output
  limit, at the endpoint's prices) could cross the budget.
- **A transform with two statements reached the database.** It is now
  rejected at submission, with an error that states the
  one-statement-per-table rule.

## [0.1.0] - 2026-12-15

First release. Amigo runs Postgres-to-Postgres data migrations whose SQL
transforms are written by a language model, checks every chunk against the
source with plain code, and swaps the new data in only after a person
approves.

### Added

- **Chunk engine.** Each table is split into chunks on its source key. A chunk
  is streamed out of the source with `COPY` into a landing table, transformed
  into the shadow schema `app_next`, and checked, in one target transaction. A
  ledger in `amigo_meta` records every chunk, so a run that is killed resumes
  from the first unfinished chunk. Chunks run in parallel and the first failed
  chunk stops the load. Foreign keys and secondary indexes are added after the
  load.
- **Shadow-schema cutover and rollback.** Cutover renames `app` to `app_prev`
  and `app_next` to `app` in one transaction, and needs an approver. Rollback
  swaps them back. `app_prev` is kept until someone discards it.
- **Independent checker.** Plain SQL and small Python functions, with no model
  involved. It always reads the real source, never the landing tables. Per
  chunk it compares row counts and a hash of every row normalized through a
  column mapping; it also checks that orphaned rows are quarantined rather
  than loaded or dropped, and evaluates invariants on the whole tables. The
  agent never sees the mapping. Seven planted bugs in `tests/planted_bugs/`
  are each caught by the tests.
- **Model layer.** One adapter for the OpenAI-compatible chat completions API,
  so it works with Ollama (the default, `qwen2.5-coder:7b`), vLLM, LM Studio,
  or a gateway such as LiteLLM in front of hosted models. Endpoints are
  configured in `configs/models.toml`; API keys are read from named
  environment variables and never written to a file. Models that don't emit
  tool calls reliably can use fenced-SQL mode (`supports_tools = false`). Each
  run has token, cost and time budgets, and up to three attempts.
- **Data exposure.** Each run has a policy: `schema_only`, `masked` (default)
  or `raw`. Columns tagged as sensitive are never sent to a model as values
  under any policy, and tables with tagged columns can only use endpoints
  marked `internal`. Under `masked`, other text and timestamps are replaced
  with shape-preserving fakes and numbers are sent as they are. API responses
  never contain raw values of tagged columns.
- **Roles and separation of duties.** Four roles (viewer, operator, approver,
  admin) that don't include each other. By default the person who started a
  run can't approve it; a one-person install can turn this off with
  `amigo admin settings --separation-of-duties off` or on the Admin page.
  Every action, including refused ones, is in the audit log with the user and
  role. Passwords are hashed with scrypt, with lockout after repeated
  failures.
- **Web UI.** Run list, run page with a pipeline stepper, a live chunk grid
  (keyboard navigable, tested at 10,000+ chunks), attempts and model calls,
  the checker report, an approval panel, and admin screens for users, tokens,
  endpoints, column tags and settings. Light and dark themes, works at phone
  width, no axe violations on the tested pages.
- **`make demo`.** Starts three Postgres 17 databases, seeds about 1.1 million
  synthetic rows, and launches a run with a stub model that makes a planted
  mistake on its first attempt, so you can watch the checker catch it and the
  retry pass. No model or API key needed.

### Known limits

- Postgres to Postgres only, one source table per target table.
- The source must not change during a run.
- The checker verifies that first and last names join back to the full name,
  but not where the split happens.

[Unreleased]: https://github.com/kunal768/amigo-migrate/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/kunal768/amigo-migrate/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/kunal768/amigo-migrate/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/kunal768/amigo-migrate/releases/tag/v0.1.0
