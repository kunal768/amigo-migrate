# Amigo

[![CI](https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml/badge.svg)](https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml)

Verified data migrations, written by AI and approved by people.

Amigo lets a language model write the transformation for a data
migration, then checks its work with plain code. The new data loads
into a shadow copy in chunks, every chunk is compared with the source,
and nothing goes live until the checks pass and a person approves.
If anything is wrong, the live data is never touched.

**Status:** v0.1. Postgres to Postgres today. Verify mode, MongoDB
sources and Python transforms are next ([roadmap](#roadmap)).

- Works with any OpenAI-compatible model, including local models
  through Ollama. Data stays in your network unless you choose an
  external endpoint.
- Verification never uses a model: row counts, row hashes and
  invariants, computed in SQL.
- Chunked, resumable loads with an atomic cutover and one-step
  rollback.
- Roles, separation of duties, masking of sensitive columns and a
  full audit log.
- A web UI for watching runs live, reviewing failures and approving.

Try it in under a minute with `make demo`. No model or API key needed.

Screenshots and recordings use synthetic demo data.

![A run waiting for approval: the pipeline stepper, the chunk grid and the approval bar](docs/images/run-awaiting-approval.png)
*A finished run waiting for approval.*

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
   chunk is marked done, all in one target transaction. A chunk ledger
   in `amigo_meta` records each chunk, so a run that is killed resumes
   from the first unfinished chunk. Chunks run in parallel; the first
   failed chunk stops the load.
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

| A run that used up its attempts | The run page at phone width |
| --- | --- |
| ![A failed run: two attempts, both failed the sample check](docs/images/run-failed-checks.png) | ![The run page on a phone](docs/images/mobile-run.png) |

## Connecting models

Amigo uses one adapter for the OpenAI-compatible API, so it works with
Ollama (the default), vLLM, LM Studio, or a gateway such as LiteLLM in front
of hosted models. Models that don't emit tool calls reliably can answer in
fenced SQL instead. Details: [docs/models.md](docs/models.md).

## Security model

Read access is enforced by Postgres roles, the checker never uses a model,
and the agent never sees the checker's mapping. Sensitive columns never reach
a model or an API response as values, and every action is audited with the
user and role. Details: [docs/security.md](docs/security.md).

## Design decisions

Why chunks move with `COPY`, why the checker is plain code, why the mapping
is hidden from the agent and why the task must state every rule:
[docs/design.md](docs/design.md).

## Roadmap

### Current limits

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

### Next

- **v0.2: verify mode.** Run the checker against a migration that another
  tool loaded: point Amigo at a source and a target, give it the mapping,
  and get the same per-chunk report without the agent or the engine.
- **v0.2: product foundation.** `amigo init`, a general project config in
  place of the demo files, reference docs, a pip package and a Docker image.
- **v0.3: MongoDB to Postgres.** A connector interface, and a MongoDB source
  whose documents can fan out into several target tables.
- **v0.4: Python transforms.** Transforms written in Python, run in a Docker
  sandbox, for changes that are awkward in SQL.
- **v0.5: model evaluation.** A suite that runs models against the planted
  bugs and tasks, and reports how often each one produces a transform that
  passes.

### Later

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

Setup, the gates and the rules for changing checks are in
[CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in
[CHANGELOG.md](CHANGELOG.md). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).
