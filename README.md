# Amigo

[![CI](https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml/badge.svg)](https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml)

Amigo runs Postgres-to-Postgres data migrations whose SQL transforms are
written by a language model, and checks every row against the source with
plain code before anything goes live. The new data is loaded into a shadow
schema in chunks, verified chunk by chunk, and swapped in atomically only
after a person approves it.

![A run waiting for approval: the pipeline stepper, the chunk grid and the approval bar](docs/images/run-awaiting-approval.png)
*Demo data. A finished run waiting for approval.*

## Quickstart

You need Docker, [uv](https://docs.astral.sh/uv/) and Node 22 or later (npm).

    make demo

This starts three Postgres 17 databases (source, staging, target), seeds the
source with about 1.1 million synthetic rows, builds the UI, starts the
server and launches one migration run. The run uses a stub model that is
told to make a mistake on its first attempt, so you can watch the checker
catch it and the agent fix it. When the run is waiting for approval, the
command prints the URL (http://localhost:8000) and three one-time passwords:
log in as `demo-approver` to approve the cutover.

From a clean checkout on a laptop with a fast connection, `make demo` took
49 seconds, including the Postgres image pull and the npm and Python
installs. It doesn't need a model or an API key.

`make demo-reset` stops everything and deletes the demo databases and state.
`make help` lists the other targets.

| The sabotaged first attempt is caught, the second passes, an approver cuts over | The server is killed mid-load and the run resumes where it stopped |
| --- | --- |
| ![Recording: sabotage caught, retry, approval, cutover](docs/media/a-sabotage-caught-retry-approve.gif) | ![Recording: load killed and resumed](docs/media/b-killed-and-resumed.gif) |
| [MP4](docs/media/a-sabotage-caught-retry-approve.mp4), 26 s | [MP4](docs/media/b-killed-and-resumed.mp4), 20 s |

## How it works

A run moves through fixed states:

    PLANNING -> SAMPLE_RUN -> SAMPLE_CHECK -> LOADING -> FINAL_CHECK -> AWAITING_APPROVAL -> CUTOVER -> DONE

1. **Planning.** The agent reads the source and target schemas and a task
   description, and submits one SQL statement per target table. Each
   statement converts one chunk of source rows, bounded by `:lo` and `:hi`
   on the source key.
2. **Sample run and check.** The transforms run on a sample in a staging
   database and the checker verifies it. If a check fails, the agent gets
   masked feedback and tries again, up to three attempts.
3. **Load.** The engine copies each chunk out of the source with `COPY`
   into a landing table in the target, runs the transform into the shadow
   schema `app_next`, and the checker verifies that chunk before the
   chunk is marked done, all in one target transaction. A chunk ledger in `amigo_meta` records each chunk, so a run
   that is killed resumes from the first unfinished chunk. Chunks run in
   parallel; the first failed chunk stops the load.
4. **Final check.** Secondary indexes and foreign keys are added, and the
   checker runs the whole-table checks and invariants against the source.
5. **Approval and cutover.** An approver reviews the report and approves.
   The cutover renames `app` to `app_prev` and `app_next` to `app` in one
   transaction. Rollback swaps them back.

The checker compares a hash of every row, normalized through a column
mapping, between the real source and `app_next`. It also compares row counts
per chunk, checks that orphaned rows were quarantined rather than loaded or
dropped, and evaluates invariants such as "the number of customers with no
email is unchanged". Hashing happens in SQL; no table is pulled into Python.

```mermaid
flowchart LR
  UI["Web UI"] -->|"/api, same origin"| API["API (FastAPI)"]
  CLI["CLI"] --> ORCH
  API --> ORCH["Orchestrator<br/>states, budgets, audit"]
  ORCH --> AGENT["Agent<br/>read_schema, submit_transform"]
  AGENT -->|"masked feedback only"| MODELS["Model interface<br/>OpenAI-compatible adapter"]
  ORCH --> ENGINE["Engine<br/>chunk ledger, COPY, app_next"]
  ORCH --> CHECKER["Checker<br/>plain SQL, no model"]
  ENGINE -->|"COPY out, read-only role"| SRC[("Source")]
  ENGINE -->|"write role"| TGT[("Target<br/>app, app_next, app_prev")]
  CHECKER -->|"read-only role"| SRC
  CHECKER -->|"read-only role"| TGT
  ORCH --> CUT["Cutover<br/>rename schemas"]
  CUT --> TGT
```

The repository includes seven planted bugs in `tests/planted_bugs/`, each a
plausible transform mistake (a dropped NULL email, a truncated name, a time
zone shift, rounded amounts, orphans loaded, orphans silently dropped, a
chunk boundary off by one). The tests require the checker to catch each one
and to pass the correct transform.

## Connecting models

Amigo talks to models through one adapter for the OpenAI-compatible chat
completions API. Endpoints are defined in `configs/models.toml`:

```toml
[endpoints.local-ollama]
base_url = "http://localhost:11434/v1"
model = "qwen2.5-coder:7b"
api_key_env = ""          # the name of an environment variable, never the key
locality = "internal"     # "internal" or "external"
context_window = 16384
supports_tools = false
```

- **Ollama** (the default). Install Ollama, run
  `ollama pull qwen2.5-coder:7b`, and start it with
  `OLLAMA_CONTEXT_LENGTH=16384`.
- **vLLM, LM Studio, llama.cpp server** or any other server that speaks the
  OpenAI-compatible API: set `base_url` and `model`.
- **Hosted models on Bedrock, Vertex AI or Azure OpenAI**: put a gateway such
  as LiteLLM in front of them and point an endpoint at the gateway. Mark it
  `external` unless you operate it inside your own boundary.

API keys are read from the named environment variable at call time and are
never written to a file.

**Tool calls or fenced SQL.** With `supports_tools = true` the model uses two
tools, `read_schema` and `submit_transform`. Some models, including
`qwen2.5-coder:7b` through Ollama, write tool calls as plain text instead of
emitting them. For those, set `supports_tools = false`: the model then
answers with one fenced SQL block per table, headed `-- table: <name>`.
A run whose failures were all tool calls written as text stops with the
reason `tool_calls_as_text`, which says to switch modes.

Each run has a budget for tokens, cost and wall time, set under `[budgets]`.

## Security model

- **Read access is enforced by Postgres.** Every read connection uses the
  `amigo_reader` role, which has SELECT-only grants. Only the engine and the
  cutover module hold the target's write connection, and tests fail if any
  other module uses it.
- **The checker never uses a model,** and always reads the real source, never
  the landing tables the agent's SQL reads from.
- **The agent can't see the answer key.** It never reads `configs/` or the
  checker's column mapping, and does no file I/O. It gets the two schemas, the
  task description and masked feedback. Tests fail if a mapping expression
  appears in any prompt.
- **Data exposure is set per run:** `schema_only`, `masked` (default) or
  `raw`. Columns an admin tags as sensitive (email and phone in the demo
  config) are never sent to a model as values under any policy; the model
  gets a description such as `[31 chars: letters, digits, punctuation]`.
  Under `masked`, other text and timestamps are replaced with
  shape-preserving fakes, and numbers are sent as they are. Tables with
  tagged columns can only use endpoints marked `internal`.
- **API responses never contain raw values of tagged columns,** for any role.
- **Data from the database is marked untrusted** in prompts, and the model is
  told not to follow instructions inside it.
- **Roles and separation of duties.** Amigo has four roles: `viewer` (read
  runs, reports and the audit log), `operator` (start runs and dry runs,
  resume), `approver` (approve the cutover, reject, roll back) and `admin`
  (users, tokens, endpoints, column tags, settings). Roles don't include each
  other: an admin can't approve and an approver can't start runs unless they
  also hold those roles. By default the person who started a run can't
  approve it. **A one-person install gives its user all four roles and
  turns separation of duties off**, either with the commands below or with
  the switch on the Admin page. Both changes are recorded in the audit log.

      uv run amigo admin create-user --username you --role viewer --role operator --role approver --role admin
      uv run amigo admin settings --separation-of-duties off

- **Every user action is in the audit log** with the user and role,
  including refused actions.
- **Sign-in.** Passwords are hashed with scrypt and must be at least 12
  characters. Repeated failures lock the account for 15 minutes; lockouts and
  rate limits survive restarts. API tokens are stored hashed.
- **One origin.** The API is served under `/api` from the same origin as the
  UI, with no CORS. Cookie-authenticated requests that change anything need
  the `X-Amigo-Request: 1` header. The server warns at startup if it listens
  on a public address without secure cookies.
- **Runs use a snapshot.** A run keeps the checker config, endpoint and task
  it started with, including when it resumes.

![A run's approval panel telling an approver that someone else must approve](docs/images/approval-separation-of-duties.png)
*Demo data. The approver who started this run is asked to find another approver.*

![Admin screen for column tags](docs/images/admin-column-tags.png)
*Demo data. An admin tags the columns that must never reach a model.*

## Design decisions

- **COPY, not a foreign data wrapper.** Each chunk is streamed out of the
  source with `COPY` and into a landing table in the target. This needs no
  extension on either database, works across networks where the target
  can't reach the source, and gives a clear unit of work to record, retry
  and verify.
- **The checker never uses a model.** It is plain SQL and small Python
  functions, so a check can be read and explained, and a model that writes a
  wrong transform can't also write a check that accepts it.
- **The mapping is hidden from the agent.** The checker's column mapping says
  how each target column derives from the source. If the agent could read
  it, it could copy the expected answer instead of working it out, and a
  passing check would prove less.
- **The task description must state every rule the checker enforces.**
  Because the agent can't see the mapping, a rule the checker enforces but
  the task doesn't mention would be an unfair test. `tasks/demo.md` lists
  each one, and tests check that transforms which follow the task, in any
  of the ways it allows, pass.
- **Shadow schema and rename.** Loading into `app_next` and renaming schemas
  makes the cutover a single transaction and keeps the old data as
  `app_prev` for rollback until someone discards it.

![A failed run: two attempts, both failed the sample check](docs/images/run-failed-checks.png)
*Demo data. A run that used up its attempts, with the failing checks and the transform under review.*

## Current limits and roadmap

- **The first/last name split isn't checked.** The checker verifies that
  `first_name` and `last_name`, joined with a space, equal the source
  `full_name`, so nothing is lost or truncated. It doesn't check where the
  split happens: "José María / García" and "José / María García" both pass.
  The only check on the split itself is that a non-empty `full_name` never
  produces an empty `first_name`.
- **The source must not change during a run.** Each chunk is copied, and later
  checked, against the source as it is at that moment. Rows written to the
  source after their chunk has been copied are missed, and the final check
  will report them as mismatches. A live source needs change data capture
  (CDC), which is on the roadmap.
- **Postgres to Postgres only,** with one source table per target table.

Planned:

- Live migrations: after the chunked load, replay changes from the source's
  write-ahead log until the target catches up, then cut over.
- A second model that writes the expected column mapping without seeing the
  agent's transform.
- Connectors for CSV and Parquet, DuckDB, a cloud warehouse and REST APIs.
- Native adapters (Anthropic, Bedrock, Vertex, Azure OpenAI) behind the same
  interface, for features the OpenAI-compatible API doesn't expose.
- Opt-in parsing of tool calls written as text (`tool_call_format`).
- Sampling parent rows by reference during sample runs.
- `amigo prune` for quarantined rows and ledger rows of finished runs.
- Single sign-on with OIDC, and an audited permission to reveal tagged values.
- Rebuilding the planning conversation from the event log after a crash.
- A Go version of the checker using the same config and report format.

![The run page on a phone](docs/images/mobile-run.png)
*Demo data. The run page at phone width.*

## Development

    make test       # Python tests against the full seed (about 10 minutes)
    make test-ui    # Vitest
    make e2e        # Playwright: run pages, screenshots with axe checks, the UI gate
    make gates      # scripts/gate_m0.sh (seed fingerprints) and scripts/gate_m4.sh
    make record     # re-record the two videos into docs/media/

The tests need the databases from `docker compose up -d --wait`. To run them
against a smaller seed, set `AMIGO_SEED_SCALE` before the source database is
first created, for example `AMIGO_SEED_SCALE=0.1 docker compose up -d --wait`
after `make demo-reset`. Test expectations are derived from the seeded data,
so the suite passes at any scale; CI uses 0.1.

Playwright screenshots are written to `frontend/e2e/screenshots/`. The ones in
`docs/images/` are a curated copy.

`PLAN.md` is the full specification. `CLAUDE.md` holds the rules the coding
agent that built Amigo worked under.

## License

Apache License 2.0. See [LICENSE](LICENSE).
