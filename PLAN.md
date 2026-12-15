# Amigo: build plan

## Name

The project is called **Amigo** (a-MIG-o, for migration). The GitHub repo and the PyPI package are both `amigo-migrate`, because `amigo` is already taken on PyPI. Use `amigo` as the CLI command and as the Python import name (`import amigo`).

## What this is

A harness for AI agents that do data engineering work. The agent reads a source and a target and writes the transformation. Amigo then moves the data in chunks, checks every chunk with plain code (no model involved), and loads everything into a shadow copy of the target. The live target only changes when every check has passed and a person approves the cutover.

The reason it exists: AI-written migrations and pipelines often look right while silently dropping or corrupting rows. Amigo is built to catch that before production data is touched, and to work on tables too large to copy or check in one go.

**Who it's for.** Data teams and enterprises, self-hosted. It is one tool, with permission scopes (viewer, operator, approver, admin) instead of separate products. It is model-neutral: it talks to any OpenAI-compatible endpoint, so a team can run a local model (Ollama, vLLM, LM Studio, llama.cpp) next to its data, or route through a gateway it already operates (LiteLLM in front of Bedrock, Vertex, Azure or Anthropic; OpenRouter; OpenAI). Admins decide which endpoints exist, which are internal, which columns are sensitive, and how much data a model may see.

## Scope for the first build

In scope:

- Postgres to Postgres, three databases in Docker: source, staging, target.
- Large tables from the start: about 100,000 customers and 1,000,000 orders in the demo.
- Chunked, parallel, resumable data movement with a chunk ledger.
- Per-chunk verification plus whole-table checks before cutover.
- Shadow-schema loading with an atomic cutover and a one-step rollback.
- The agent loop, an API, and a web UI.

Out of scope for now: other engines, files, warehouses and APIs; live migrations with change data capture (CDC); a second model that writes an independent mapping. These are listed under "Later".

## Stack

- Python 3.12, managed with `uv`, for the checker, agent, chunk engine, orchestrator and API.
  - `psycopg` (v3), using its `COPY` support for bulk transfer and `psycopg_pool` for connections
  - `httpx` for model calls: one adapter for OpenAI-compatible chat-completions APIs, behind a provider-neutral interface (`amigo/models/`). No provider SDK.
  - `pydantic` for config, events and reports
  - `fastapi` + `uvicorn` for the API, with server-sent events (SSE) for live updates
  - `sqlite3` for run history and the audit log
  - `pytest` for tests
- TypeScript, React, Vite, Tailwind CSS and shadcn/ui for the UI, with TanStack Query for data fetching and Shiki for SQL highlighting.
- Docker Compose for the three Postgres databases.

### Database settings

All three Postgres containers run with durability at the defaults: `fsync = on`, `synchronous_commit = on`, `full_page_writes = on`, `wal_level = replica`. Amigo never turns these off.

The one write-ahead-log setting Amigo changes is `max_wal_size = 256MB` (the Postgres default is 1GB). It is a soft checkpoint trigger: once that much WAL has been written since the last checkpoint, Postgres starts a new one and can recycle the old WAL. It doesn't affect durability: every commit is still flushed to disk before it is acknowledged. The cost is more frequent checkpoints during bulk loads (more disk I/O, and somewhat more total WAL because of full-page images after each checkpoint); the benefit is that WAL can't grow to several GB per database, which filled the development machine's disk during M2. Crash recovery is also faster.

One durability trade-off is deliberate and separate: landing tables (`amigo_landing.*`) are `UNLOGGED`. They skip WAL, and Postgres empties them after a server crash. That's safe because a chunk's landing rows are inserted and deleted inside the chunk's own transaction and are never committed.

## How data moves (the main design decision)

Postgres can't run one SQL statement that reads from one database and writes to another, and the agent's transform is an `INSERT ... SELECT` from `legacy` tables into `app` tables. So the raw rows have to be next to the destination when the transform runs. Amigo does this the way production migration tools do: in chunks.

1. **Plan chunks.** For each source table, split the primary key range into chunks of about 10,000 rows. Boundaries are computed once at the start of a run and stored, so every worker and every resume uses the same chunks.
2. **Copy one chunk.** Stream that key range from the source into a landing table in the destination database (`amigo_landing.<table>`) with Postgres `COPY`. `COPY` is the fastest bulk path Postgres has. Landing tables are `UNLOGGED`, since they are temporary.
3. **Transform one chunk.** Run the agent's SQL with the chunk's bounds filled in (`WHERE id >= :lo AND id < :hi`), writing into the shadow schema `app_next`.
4. **Verify one chunk.** Before committing, compare the chunk's row count and hash on the source and in `app_next`. Hashes are computed inside Postgres with SQL, so rows never travel to Python just to be hashed.
5. **Commit and record.** The chunk's rows and its ledger entry (`amigo_meta.chunks`) are committed in the same transaction. A chunk is either fully written and recorded, or not written at all.
6. **Clean up.** Truncate that chunk's landing rows. At most a few chunks of raw data exist in the destination at any time, so disk use stays bounded no matter how large the source is.

Workers process chunks in parallel (4 by default). Tables run in foreign-key order, so `customers` finishes before `orders` starts.

If a run dies, `amigo resume <run_id>` reads the ledger, skips finished chunks, and continues. Nothing is copied twice and nothing is skipped.

**Why not `postgres_fdw`?** FDW lets one database query another, but it doesn't reduce data movement for a migration: every row still crosses the network. A single large `INSERT ... SELECT` through FDW can't run in parallel or resume, and it holds one huge transaction. It also requires storing source credentials inside the destination databases. Chunked `COPY` is faster, resumable and simpler to secure.

**Why a shadow schema?** Chunks commit one at a time, so a half-finished run would otherwise leave the live `app` schema half migrated. Instead, every chunk goes into `app_next`. When all chunks pass and the whole-table checks pass, cutover renames the schemas in one transaction (`app` becomes `app_prev`, `app_next` becomes `app`). That swap is instant, and rollback is the same rename in reverse. The live schema is never in a partial state.

**Constraints and indexes come after the load.** `app_next` is created with tables, primary keys and the enum only (`seed/target_schema.sql`). There is no foreign key and no secondary index during `LOADING`, which keeps chunk inserts fast and means a bad transform's rows land where the checker can see and name them, instead of failing with a Postgres error. During `FINAL_CHECK`, before approval, the engine:

1. creates the secondary indexes (`seed/target_indexes.sql`);
2. adds each foreign key with `ADD CONSTRAINT ... NOT VALID` (instant, guards new writes only);
3. runs `VALIDATE CONSTRAINT`, which scans the existing rows (`seed/target_constraints.sql`).

A validation failure is recorded in the report as a failed check (for example `fk_orders_customer_id`), exactly like a checker failure, and the run can't reach `AWAITING_APPROVAL`. The person approving the cutover is approving a schema that already has every constraint in place.

## Architecture

```mermaid
flowchart LR
  UI["Web UI<br/>React + shadcn/ui"] -- "REST + SSE" --> API["API<br/>FastAPI"]
  API --> ORCH["Orchestrator<br/>run state machine"]
  ORCH --> AGENT["Agent<br/>LLM writes transform"]
  AGENT -- "masked feedback only" --> MODELS["Model interface<br/>OpenAI-compatible adapter"]
  MODELS --> EP[("Endpoint<br/>internal or external")]
  ORCH --> ENGINE["Chunk engine<br/>COPY, workers, ledger"]
  ORCH --> CHECK["Checker<br/>plain code, no LLM"]
  ORCH --> CUT["Cutover<br/>only after approval"]
  ORCH --> STORE[("SQLite<br/>runs, events, audit")]
  AGENT -- "read schema" --> SRC[("Source DB")]
  ENGINE -- "COPY chunks" --> SRC
  ENGINE -- "sample run" --> STG[("Staging DB")]
  ENGINE -- "full run into app_next" --> TGT[("Target DB")]
  CHECK -- "compare" --> SRC
  CHECK -- "compare" --> STG
  CHECK -- "compare" --> TGT
  CUT -- "rename schemas" --> TGT
```

### Components

**Checker (`amigo/checker/`).** Takes a TOML config and connections, and returns a JSON report. It never imports from the agent, and the agent never imports from it. Two levels of checks:

- Per chunk: row count, and a hash over the columns listed in the config, computed in SQL as an ordered aggregate over the key range. Each column is a pair of SQL expressions, one per side, plus a type. Columns copied unchanged (IDs, emails) use the same expression on both sides. Columns the transform reshapes use the expected mapping, written by a person in the config: for example `s.full_name` on the source against `concat_ws(' ', t.first_name, t.last_name)` on the target, or `trim(s.amount)::numeric` against `t.amount_cents / 100.0`. Values are normalized by type inside the SQL before hashing: timestamps to UTC, numbers to a fixed scale, NULL and empty string handled the same way on both sides.
- Whole table, before cutover: total row counts, and invariants from the config, written as pairs of SQL queries that must return equal results on source and target. An invariant can also compare a target query against a fixed expected value. Examples: `sum(amount)*100` over non-orphan source orders equals `sum(amount_cents)` on target; every `orders.customer_id` exists in `customers`; the NULL-or-empty `email` count matches on both sides; no NULLs in `orders.amount_cents`; no NULLs in `customers.created_at`.
- Quarantine, for tables that can reject rows (`orders` in the demo). The checker finds orphans on its own, with an anti-join on the source (`legacy.orders` with no matching `legacy.customers`). It never trusts the transform's idea of what an orphan is. It then verifies two things, per chunk and for the whole table:
  1. Source order count = loaded orders + rejected orders.
  2. The set of rejected keys exactly equals the set of orphan keys. Both sides compute a count and an ordered SQL hash of their keys over the key range, and the checker compares them. Only when they differ does it fetch the keys in that one chunk, to report which are missing from quarantine and which were quarantined wrongly. Counts alone can't catch a transform that quarantines the wrong rows while loading an orphan in their place, but the set comparison can.

The checker always compares against the real source database, never against landing tables. If the copy step loses rows, the checker catches it like any other bug.

**Chunk engine (`amigo/engine/`).** Plans chunk boundaries, runs the copy, transform, verify and commit steps for each chunk, manages the worker pool, writes the ledger, and handles resume. It runs in two modes: a sample run in staging and a full run into the target's `app_next`. In a sample run, each table follows its `sample` setting in the config. A parent table that other tables reference (`customers`) uses `sample = "full"` and loads completely, because a child's transform looks up its parents in `app_next`. A child table (`orders`) uses `sample = "edges"` and loads only its first, middle and last chunks.

On the first chunk that fails verification or raises a SQL error, the engine stops claiming new chunks (fail-fast), lets in-flight chunks finish, and marks the run `failed`. The failing chunk's transaction is rolled back, and its ledger row records the checker's failure details. Every run, including each agent retry, starts by dropping and rebuilding `app_next`, so no rows from a failed attempt survive into the next one.

Tests can make the engine pause mid-`COPY` through one small fault hook (`AMIGO_FAULT=pause_in_copy:<n>`), which does nothing unless that variable is set.

**Agent (`amigo/agent/`).** Gets both schemas and a short task description, and returns one SQL transform per target table. Each transform must use the `:lo` and `:hi` placeholders on the driving table's key; the engine rejects any transform without them. The agent has exactly two tools, `read_schema(side)` and `submit_transform(table, sql)`, and no tool that writes to any database. When checks fail, it receives compacted, masked feedback (see "Context handling" and "Data exposure") and tries again, up to 3 attempts.

Every tool call is validated against its schema. A malformed call (bad JSON, missing or extra fields, wrong types, unknown tool) gets a clear error back as the tool result and counts against the attempt; too many malformed calls fail the attempt. If the endpoint has `supports_tools = false`, the agent runs in fallback mode: schemas are already in the prompt, and the model is asked to answer with one fenced ```sql block per table, each starting with `-- table: <name>`, which Amigo parses and validates the same way.

The agent never sees `configs/` or the checker's column mapping: the config is the independent definition of "correct", and a transform written while looking at it would be checked against its own answer key. The agent receives only the two schemas, through `read_schema`, and the task description, passed in as text. The agent package does no file I/O, and its tools take no paths.

**Model interface (`amigo/models/`).** A small provider-neutral interface: send a list of messages (and tool definitions, when supported), get back text and/or tool calls, token usage (including cached tokens, when the endpoint reports them) and latency. One adapter is built: OpenAI-compatible chat completions over `httpx`, which covers Ollama, vLLM, LM Studio, llama.cpp, OpenAI, OpenRouter, and LiteLLM as a gateway in front of Bedrock, Vertex, Azure and Anthropic. Native adapters can be added later behind the same interface. Tests use a fake client that replays scripted responses.

Endpoints are defined by admins in `configs/models.toml`:

- `base_url`, `model`, and `api_key_env`: the *name* of an environment variable holding the key. Keys are never stored in the file.
- `context_window` (tokens) and prices per million tokens (`input`, `cached_input`, `output`), defaulting to 0 for local endpoints.
- Capability flags: `supports_tools`, `supports_strict_schema`, `supports_prompt_caching`.
- `max_malformed_calls_per_attempt` (default 3): malformed tool calls tolerated in one attempt before it fails.
- `locality = "internal" | "external"`: internal means the endpoint runs inside the organization's boundary (a local model, or a gateway the organization controls).

**Budgets per run:** total tokens, total cost (from the endpoint's prices), wall-clock time, and a context budget derived from the endpoint's context window. A per-call timeout applies to every model call. Exceeding any budget fails the run cleanly (`FAILED`, with the reason in the events). Every model call writes an event with latency, input/cached/output tokens, cost, and the cache hit rate when the endpoint reports cached tokens.

**Context handling.**

- Prompt order is fixed: system prompt, tool definitions, both schemas and the task description first. That prefix is identical for every attempt of a run and contains nothing run-specific (no run ID, no timestamps), so endpoints with prompt caching can reuse it. Attempts and feedback come after it. A test checks that the prefix is byte-identical across attempts.
- Feedback is compacted before it is sent. Identical failures across chunks (same check, same kind of difference) are grouped into one pattern with a count and a few example key ranges, and sample rows are capped at 3 per failed check. Planted bug 7's 101 failing chunks become one grouped entry.
- If the conversation would exceed the context budget, older attempts are replaced by a short summary: their SQL plus which checks failed.

**Data exposure.** Each run has a policy, `schema_only`, `masked` (default) or `raw`, recorded on the run together with the endpoint used. What a model may see depends on the policy and on the kind of column:

| Column | `raw` | `masked` | `schema_only` |
|---|---|---|---|
| Tagged sensitive (any type) | description only | description only | nothing |
| Untagged text and timestamps | real values | deterministic fakes | nothing |
| Untagged numbers | real values | real values | nothing |

- **Tagged sensitive columns are never sent as values, under any policy.** Under `raw` and `masked` the model gets a description instead: length, the character classes present, and the count of accented or non-ASCII characters, for example `[300 chars: letters, spaces; 2 accented]`. A truncation still shows, because the two sides' lengths differ. Under `schema_only`, nothing is sent for them.
- **Untagged text and timestamps** under `masked` get shape-preserving fakes. Each character is replaced by another of the same class (letters stay letters in the same case and script, accented letters stay accented, digits stay digits, punctuation and spaces stay in place), so lengths and prefixes survive and a truncation stays visible. Timestamps are shifted by one run-wide offset in whole days, so a time-zone shift stays visible. The substitution is deterministic within a run (keyed by a per-run secret and the character's position), so equal values mask equally and a truncated target is still a prefix of its masked source.
- **Untagged numbers** are sent as real values under both `raw` and `masked`, because masking them would break unit relationships such as `amount` against `amount_cents`, and with them the rounding bugs the agent needs to see.
- **Under `schema_only`** the model sees schemas, check names, key ranges and counts, and no values or descriptions at all.

Admins tag sensitive columns in the checker config (`sensitive = true`). A table with any tagged column may only be sent to an endpoint marked `internal`; a run that would break this refuses to start. Key columns can't be tagged, because key ranges are how failures are located. All of this runs in `amigo/orchestrator/feedback.py`, before anything reaches a model adapter. Sample values travel inside clearly marked untrusted-data blocks, which the system prompt says are data, never instructions.

**Orchestrator (`amigo/orchestrator/`).** A state machine for each run:

`PENDING → PLANNING → SAMPLE_RUN → SAMPLE_CHECK → (back to PLANNING on failure) → LOADING → FINAL_CHECK → AWAITING_APPROVAL → CUTOVER → DONE`, or `FAILED` / `REJECTED` / `ROLLED_BACK`.

`LOADING` writes only to `app_next`, which nothing reads, so it doesn't need approval. `FINAL_CHECK` builds secondary indexes, adds and validates foreign keys (see "Constraints and indexes come after the load"), and runs the checker's whole-table checks; any failure there fails the run. Approval guards the cutover, the only step that changes what the live schema contains. Every state change, agent step and chunk result is written to SQLite as an event and streamed to the UI.

**Database roles.** Every read connection (agent, checker, API) logs in as `amigo_reader`, which holds `CONNECT`, schema `USAGE` and `SELECT` and nothing else, not even `TEMP`. Read-only access is enforced by the database's grants, not by naming or by a session setting. Writes to staging and target go through `amigo_writer`, which owns the `app*`, `amigo_landing` and `amigo_meta` schemas. The source has no write role at all.

**Cutover (`amigo/cutover/`).** The only code allowed to rename schemas in the target. It requires an approval record (who approved and when), performs the rename and sets `amigo_meta.runs.status` to `cut_over` in one transaction, and keeps `app_prev` for rollback. `amigo rollback <run_id>` swaps the schemas back and sets `rolled_back`, also in one transaction. Cutover refuses if `app_prev` already exists. `amigo discard-prev <run_id>` drops `app_prev`, and with it the ability to roll back, but only after the user retypes the run ID.

**Permissions (M4).** Users can hold several roles; their permissions combine. Admin does not automatically get operator or approver powers, and approvers can't start runs without the operator role (a one-person install gives its user all four roles).

| | viewer | operator | approver | admin |
|---|---|---|---|---|
| read runs, events (SSE), chunks, reports, audit log | ✓ | ✓ | ✓ | ✓ |
| start a run or dry run; resume | | ✓ | | |
| approve (cutover), reject, roll back | | | ✓ | |
| users and tokens, endpoints, policies, column tags, settings; view connections | | | | ✓ |

- Local users with passwords (scrypt, per-user salt) and API tokens (stored as SHA-256 hashes, shown once, optional expiry, revocable). The first admin is created locally with `amigo admin create-user`. `POST /api/auth/login` issues a 12-hour session token as an httpOnly, SameSite=Strict cookie for the UI; scripts use `Authorization: Bearer <token>`.
- Login protection: `POST /api/auth/login` is rate-limited per username and per client address, and an account is locked for 15 minutes after 5 consecutive failures. Failed logins and lockouts are audited.
- CSRF: cookie-authenticated mutating requests must also carry `X-Amigo-Request: 1`; Bearer-token requests don't need it.
- Separation of duties is an admin setting: when it's on, whoever started a run can't approve or reject it.
- Connections are read-only in the API (host, database and role; never passwords). Changing a connection means editing `.env` and restarting.
- Every action goes into the audit log with the user, their role, the run and the time.

**Data visibility for people.** API responses follow the same column tiers as model prompts: tagged sensitive columns appear only as descriptions (length, character classes, non-ASCII count) in reports, chunk details and failure samples, for every role. Quoted literals in SQL error messages are described the same way.

**Config snapshot per run.** When a run starts, the checker config, the endpoint config and the task text it will use are snapshotted and stored on the run with a SHA-256 hash. The run uses only the snapshot from then on, including on resume, and the engine stores the checker config it ran with in its ledger. Admin edits apply to later runs only. The hash is shown in `GET /api/runs/{id}` and in the audit log.

**Dry runs** run the sample in staging only and end in `SAMPLE_PASSED` (or `FAILED`); they never touch the target. **Approve** performs the cutover (`AWAITING_APPROVAL → CUTOVER → DONE`); if the cutover is refused, nothing changes and the run stays in `AWAITING_APPROVAL`. **Reject** (`AWAITING_APPROVAL → REJECTED`) marks the engine's load run `rejected` and drops `app_next` to free the disk, in one transaction in `amigo/cutover/`. **Roll back** moves `DONE → ROLLED_BACK`.

**API (`amigo/api/`).** Everything lives under `/api`, and the UI is served from the same origin: in development the Vite dev server proxies `/api` to FastAPI; in production FastAPI serves the built UI. There is no CORS configuration. Every endpoint except login requires a session or API token and checks the role. Endpoints:

- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/me`
- `POST /api/runs` (with `dry_run`), `POST /api/runs/{id}/resume`
- `GET /api/runs`, `GET /api/runs/{id}`
- `GET /api/runs/{id}/events` (SSE stream, resumable with `Last-Event-ID`)
- `GET /api/runs/{id}/chunks` (ledger state for the progress grid)
- `GET /api/runs/{id}/report` (latest checker report)
- `POST /api/runs/{id}/approve` (with the run ID retyped as confirmation), `POST /api/runs/{id}/reject`, `POST /api/runs/{id}/rollback`
- `GET /api/audit`
- `/api/admin/...`: users, tokens, settings, connections (read-only), endpoints, column tags. Admin edits to `configs/` are validated before writing, written atomically with comments preserved, and audited with a diff.

The M4 gate uses a stub OpenAI-compatible model server (`scripts/stub_model.py`) that answers with the hand-written correct transforms. It is reachable only through a test-only endpoint config (`tests/fixtures/models_stub.toml`), never through `configs/models.toml`.

### Repo layout

```
.
├── PLAN.md
├── CLAUDE.md
├── docker-compose.yml
├── pyproject.toml
├── seed/                  # source schema, target schema, data generator
├── configs/
│   ├── demo.toml          # checker config for the demo scenario (+ column tags)
│   └── models.toml        # model endpoints (no keys; env var names only)
├── tasks/demo.md          # task description given to the agent
├── amigo/
│   ├── checker/
│   ├── engine/
│   ├── agent/
│   ├── models/            # provider-neutral interface + OpenAI-compatible adapter
│   ├── orchestrator/
│   ├── cutover/
│   ├── api/
│   └── cli.py
├── tests/
│   └── planted_bugs/      # one correct and seven broken hand-written transforms
└── frontend/
```

## Demo scenario

The source is a legacy schema and the target is a cleaned-up one, so the transform has to change the data. Plain copying can't pass the checks.

Source (`legacy`):

- `customers(id, full_name text, email text, phone text, created_at timestamp)`, where `created_at` is local time with no zone
- `orders(id, customer_id, amount text, status int, placed_at timestamp)`, where `amount` is text like `"12.50"` and `status` is a code from 1 to 4

Target (`app`):

- `customers(id, first_name, last_name, email, phone, created_at timestamptz)`
- `orders(id, customer_id, amount_cents bigint, status order_status, placed_at timestamptz)`, where `order_status` is an enum

The seed generator uses `generate_series` in SQL so it runs in seconds. It creates about 100,000 customers and 1,000,000 orders, with gaps in the ID sequences (so chunks aren't all the same size), NULL emails and phones, one-word and three-word names, unicode names (about 15% of customers), 300-character strings, amounts with odd formats (`"12.5"`, `" 7.00 "`), and timestamps near daylight-saving changes.

### Orphan orders and quarantine

About 0.1% of source orders (around 1,000) are orphans: their `customer_id` doesn't exist in `legacy.customers`. The legacy schema has no foreign key, so this is valid source data, and the target's foreign key would reject these rows.

Orphans are quarantined, never silently dropped:

- The orders transform writes valid orders to `app_next.orders` and orphans to `amigo_meta.rejected_rows(run_id, table_name, source_key, reason)`, with the reason `orphan_customer_id`. Both writes happen in one statement, using a data-modifying CTE, with the `:lo`/`:hi` chunk bounds and a `:run_id` placeholder. The engine fills these in, the same way it fills in the chunk bounds.
- Rejected rows commit in the same transaction as the chunk's ledger entry. A resumed run never duplicates or loses a quarantined row.
- `rejected_rows` is part of the run's audit trail. Cutover doesn't move it, and the UI shows it on the run detail page.

Planted bugs (hand-written transforms in `tests/planted_bugs/`, one SQL file each):

1. Drops customers with NULL email (a stray `WHERE email IS NOT NULL`).
2. Truncates `full_name` to 50 characters.
3. Shifts `created_at` by treating local time as UTC.
4. Rounds amounts to whole dollars before converting to cents.
5. Inserts orders whose `customer_id` doesn't exist in the target.
6. Drops orphan orders without recording them in `amigo_meta.rejected_rows` (an inner join to customers, with no quarantine insert).
7. A chunk-boundary off-by-one: `id > :lo` instead of `id >= :lo`, which skips the first row of every chunk. It's only visible when the transform runs chunk by chunk with real boundaries.

## Milestones

This is about 14 hours of focused work, so plan for two days rather than one. Each milestone has a gate, which is a check that must pass before moving on. If time runs short, cut UI polish, never checker or engine tests.

**M0: scaffold and seed (1 hour).** Repo layout, `docker-compose.yml`, the seed generator, the `uv` project, the Vite app.
Gate: `docker compose up` starts all three databases, and the source holds about 100,000 customers and 1,000,000 orders.

**M1: checker (3 hours).** Per-chunk counts and SQL-side hashes, normalization, whole-table invariants, the JSON report, `configs/demo.toml`.
Gate: `pytest` passes, which means the correct transform passes every check, and each of the seven planted bugs fails at least one check with a report that names the table and key range or invariant. Planted bug 6 must fail the quarantine check specifically. Each planted-bug test first asserts that the transform executed without a SQL error, then asserts which checks failed, so a typo in a bug file can never count as a caught bug.

**M2: chunk engine (3 hours).** Chunk planning, `COPY` into landing tables, transform per chunk into `app_next`, per-chunk verification, the ledger, the worker pool, resume, cutover and rollback. Use the hand-written correct transform; no agent yet.
Gate: a full run of the correct transform loads all 1,000,000 orders into `app_next` and every chunk passes. Killing the process halfway and running `amigo resume` finishes the run without duplicating or skipping any chunk (verified by final counts and hashes). Cutover and rollback both work. Also:
- Every planted bug (1 to 7) runs through the real chunk engine, chunk by chunk with 4 workers, and is caught.
- The resume test kills the engine with `SIGKILL` while a chunk's `COPY` is in flight, not between chunks, then resumes and verifies that no chunk is duplicated or skipped.

**M3: agent, models and orchestrator.** The model interface and OpenAI-compatible adapter, `configs/models.toml`, the agent with its two tools (plus the no-tools fallback), tool-call validation, budgets, context handling, data exposure policies and column tags, the state machine, events in SQLite, and the CLI (`amigo run`, `amigo resume`, `amigo rollback`).
Harness gate (required): with the configured local model via Ollama, `amigo run` either reaches `AWAITING_APPROVAL` with all checks passing, or fails cleanly with correct events, within budget, and with the live `app` schema untouched. Offline tests (fake model client) cover the retry loop, budgets, malformed tool calls, the fallback mode, prefix stability, feedback compaction, masking, column tags and endpoint locality.
Quality gate (optional, run on request): with a strong model through an OpenAI-compatible endpoint, the run succeeds. Attempts, tokens, time and cost are recorded.

**M4: API, permissions and approval.** FastAPI endpoints, the SSE stream, local users and API tokens, roles, separation of duties, approval, rejection and rollback, with every action in the audit log.
Gate: with `curl`, an operator starts a run, an approver approves it, and the cutover happens; it rolls back and the previous schema is restored. A viewer can't start runs, an operator can't approve, and with separation of duties on, the operator who started a run can't approve it. Every action appears in the audit log with user and role.

**M5: UI (3 hours).** Pages from the UI spec below, connected to the API.
Gate: a full run can be started, watched live, inspected, approved and rolled back from the browser.

**M6: demo and README (1 hour).** Add a "sabotage" toggle that swaps in planted bug 1 on the first attempt. Record two short screen captures: the checker catching the bug and the agent fixing it, and a run killed halfway then resumed. Write the README: what it is, why it's useful, how to run it, current limits.
Gate: someone who has never seen the project can follow the README and run both demos.

## UI spec

Design direction: a calm, dense tool for engineers, in the style of Linear, Vercel or Supabase dashboards. Dark mode by default with a light mode toggle. One neutral palette plus one accent color, with green, amber and red reserved for status. Inter for text and JetBrains Mono for SQL, keys and numbers. No stock dashboard template, no gradients, no emoji.

Pages:

1. **Runs list.** Table of runs with status badge, source and target, start time, duration, rows moved, chunks done out of total, and checks passed out of total. A "New run" button.
2. **New run.** A short form: pick the config, set chunk size and worker count, and turn the sabotage toggle on or off. Show the tables, estimated chunk counts and invariants before starting.
3. **Run detail.** The main screen:
   - A live timeline on the left, streamed over SSE: each state change and agent step, with timestamps and attempt numbers. A failed attempt shows the checks that failed and then the retry.
   - A chunk grid at the top: one small cell per chunk, grouped by table, colored by status (pending, copying, verifying, done, failed). Rows per second and an estimated time remaining sit above it. Clicking a cell shows that chunk's key range, row counts and hashes on both sides.
   - The transform in the center: highlighted SQL for the current attempt, with tabs for earlier attempts and a diff between attempts.
   - Check results on the right: one row per check with pass or fail and source and target values. Clicking a failed check shows sample rows from both sides.
4. **Approval panel.** Fixed at the bottom of the run detail page when the run is `AWAITING_APPROVAL`: a summary (tables, rows loaded, chunks verified, invariants passed), and Approve cutover and Reject buttons. Approve asks for the approver's name and a confirmation. After cutover, the same spot shows a Roll back button.
5. **Audit log.** A read-only table of every approval, rejection, cutover and rollback, filterable by run.

Details that make it feel finished: skeleton loading states, empty states with one line of guidance, toasts for actions, keyboard shortcut `A` to approve and `R` to reject on the approval panel, and relative times with exact times on hover.

## Rules for the coding agent (copy into CLAUDE.md)

- Work one milestone at a time. Run the gate at the end of each milestone, report the result, and commit before starting the next one.
- `amigo/checker/` must not import from `amigo/agent/`, and the agent must not import from the checker. Add a test that fails if either import appears.
- Only `amigo/engine/` may write to `app_next`, `amigo_landing` and `amigo_meta` in the target, with one exception: `amigo/cutover/` may update `amigo_meta.runs.status`, in the same transaction as its schema rename. Only `amigo/cutover/` may rename or drop the `app`, `app_prev` and `app_next` schemas outside a run. Add a test that fails if any other module uses the target's write connection.
- The checker always reads the real source database, never landing tables.
- Never weaken, skip or delete a checker or engine test to make a gate pass. If a test seems wrong, stop and explain why.
- Never pull a whole table into Python memory. Stream with `COPY` and hash in SQL.
- Every read connection uses `amigo_reader`, which has SELECT-only grants. Read-only access must be enforced by the database, never just by naming or a session setting.
- The agent must never read `configs/` or the checker's column mapping. It gets only the two schemas (through `read_schema`) and the task description, passed in as text. The agent package does no file I/O. Add a test that fails if the agent's tools can reach `configs/`.
- Model calls go only through `amigo/models/`. No provider SDK is imported anywhere; the one adapter speaks the OpenAI-compatible HTTP API. Nothing outside `amigo/models/` knows which provider is behind an endpoint.
- API keys are never written to any file. `configs/models.toml` names an environment variable; the key is read from it at call time.
- Nothing reaches a model adapter without passing through `amigo/orchestrator/feedback.py`, which applies the run's data-exposure policy. Tagged columns are always masked, and tables with tagged columns may only go to endpoints marked `internal`. Tests must fail if a raw value of a tagged column, or any mapping expression from `configs/`, appears in any prompt.
- The prompt prefix (system prompt, tool definitions, schemas, task description) contains nothing that changes per run or per attempt. A test checks that it is byte-identical across attempts.
- Every user action goes into the audit log with the user and role (M4).
- The API lives under `/api` and is same-origin with the UI; never add CORS. Cookie-authenticated mutating requests require `X-Amigo-Request: 1`.
- API responses never contain a raw value of a tagged column, for any role. A test must fail if one does.
- A run uses only the config snapshot taken when it started (checker config, endpoint, task), including on resume.
- The stub model server is reachable only through test-only or demo-only endpoint configs (`tests/fixtures/`, `demo/`), never `configs/models.toml`. Only stub endpoints (`stub = true`) can run the sabotage demo.
- Keep secrets in `.env` (not committed). Commit a `.env.example`.
- Keep the checker's functions small and readable. Each check should be easy to explain in an interview.

## Later

- A Go version of the checker, using the same config and report format.
- Connectors for CSV and Parquet (pyarrow), DuckDB, a cloud warehouse, and REST APIs.
- A second model that writes the expected column mapping without seeing the agent's transform, so the agent is checked against something it didn't write.
- Cleanup path for quarantined rows: `amigo_meta.rejected_rows` keeps every run's rows as an audit record, including runs that failed. Add `amigo prune --older-than <age>`, which deletes rejected rows (and ledger chunk rows) for runs in a final state (`failed`, `abandoned`, `rolled_back`, or `cut_over` older than the given age), records what it deleted in the audit log, and never touches a run that is loading, loaded, verified or awaiting approval.
- Sample parents by reference: instead of loading a parent table in full during a sample run, load only the parent rows that the sampled child chunks reference.
- Opt-in parsing of tool calls written as text: a per-endpoint setting `tool_call_format = "native" | "text_json"` for models that write `{"name": ..., "arguments": ...}` as plain text instead of emitting OpenAI-format tool calls (as `qwen2.5-coder:7b` does through Ollama). Default `native`; until then such endpoints use `supports_tools = false` (fenced SQL), and a run whose malformed calls were all text tool calls fails with reason `tool_calls_as_text` and says so.
- Rebuild the planning conversation from the event log after a crash. Today, resuming a run that died during `PLANNING` restarts the conversation from the stable prefix plus the last feedback; earlier attempts are lost from the model's context (they remain in the event log).
- Native model adapters (Anthropic, Bedrock, Vertex, Azure OpenAI) behind the same interface, for features the OpenAI-compatible API doesn't expose (explicit prompt-cache control, server-side fallbacks).
- Revealing tagged values to people: an admin-granted permission that lets a specific role see raw values of tagged columns in the API and UI, with every reveal audited.
- Single sign-on with OIDC, mapping identity-provider groups to Amigo roles.
- Live migrations: after the chunked full load, replay changes from the source's write-ahead log (CDC) until the target catches up, then cut over. The chunk ledger and shadow schema already fit this design.