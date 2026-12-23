# Amigo

[![CI](https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml/badge.svg)](https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/amigo-migrate)](https://pypi.org/project/amigo-migrate/)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://pypi.org/project/amigo-migrate/)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

Verified data migrations, drafted by AI and approved by people.

You tell Amigo what the migration should do. A language model drafts the migration contract (which
tables load, which rows are set aside, which facts must hold) and the transforms. A person reviews and
approves the contract. Plain code then checks every chunk of the new data against the source, and
nothing goes live until the checks pass and a person approves the cutover.

**Goal → draft → review → approve → run → proof.** The model writes; people decide; the checker,
which never uses a model, proves the result.

**Documentation:** start with [Getting started](docs/getting-started.md), or
browse [all the docs](docs/index.md). `make docs` serves them as a website.

**Status:** v0.3. Postgres or MongoDB to Postgres, with SQL or sandboxed
Python transforms. A model drafts the contract and, for an empty target, the
target DDL; runs refuse a contract nobody approved. Verify mode checks a
migration that another tool loaded ([docs/verify.md](docs/verify.md)), and a
second checker written in Go checks the first.

- Works with any OpenAI-compatible model, including local models
  through Ollama. Data stays in your network unless you choose an
  external endpoint.
- Verification never uses a model: row counts, row hashes and
  invariants, computed in SQL (or from the documents, for MongoDB).
- Transforms in SQL, or in Python inside a locked-down container.
- A source profile (counts and shapes, no text values) helps the model draft; personal-looking and
  sensitive columns reach an external model as name and type only.
- MigrationBench, an open benchmark on four datasets with hidden reference contracts
  ([bench/README.md](bench/README.md)); `amigo eval` measures endpoints on the demo.
- Chunked, resumable loads with an atomic cutover and one-step
  rollback.
- Roles, separation of duties, masking of sensitive columns and a
  full audit log.
- A web UI for watching runs live, reviewing failures and approving.

Try it in under a minute with `make demo`. No model or API key needed.

![A run waiting for approval: the pipeline stepper, the chunk grid and the approval bar](docs/images/run-awaiting-approval.png)
*A finished run waiting for approval. Screenshots and recordings use synthetic demo data.*

## Quickstart

You need Docker, [uv](https://docs.astral.sh/uv/) and Node 22 or later (npm).

    make demo

This starts three Postgres 17 databases (source, staging, target), seeds the
source with about 1.1 million synthetic rows, builds the UI, starts the
server and launches one migration run. The run uses a stub model that is
told to make a mistake on its first attempt, so you can watch the checker
catch it and the agent fix it. When the run is waiting for approval, the
command prints the URL (http://localhost:8000) and three one-time passwords.
Log in as `demo-approver` to approve the cutover.

`make demo-reset` stops everything and deletes the demo databases and state.
`make help` lists the other targets. The demo scenario is described in
[docs/demo.md](docs/demo.md).

| The first attempt is caught, the second passes, an approver cuts over | The server is killed mid-load and the run resumes where it stopped |
| --- | --- |
| ![Recording: mistake caught, retry, approval, cutover](docs/media/a-sabotage-caught-retry-approve.gif) | ![Recording: load killed and resumed](docs/media/b-killed-and-resumed.gif) |
| [MP4](docs/media/a-sabotage-caught-retry-approve.mp4), 26 s | [MP4](docs/media/b-killed-and-resumed.mp4), 20 s |

From a new project to a verified cutover with no TOML editing: the databases are connected on Setup, a
model drafts the contract from a one-line goal, an operator edits one rule, a second person approves
it, then a dry run, a full run, the cutover and a check by the checker alone.

![Recording: goal, draft, review, approval, dry run, full run, cutover, verify](docs/media/c-goal-to-cutover.gif)

[MP4](docs/media/c-goal-to-cutover.mp4), 28 s

## Tested on real data

Besides the synthetic demo, Amigo was run on public sample databases with planted bad rows (orphans,
NULLs where a value is expected, messy text). The numbers come from
[docs/findings/pivot-log.md](docs/findings/pivot-log.md) and
[docs/findings/real-data-test-2026-12.md](docs/findings/real-data-test-2026-12.md).

- **Pagila** (DVD rental, 16,055 payments). The hand-written reference contract passes all 37 checks on
  a full load, and a planted `JOIN`-for-`LEFT JOIN` mistake is caught on the staging sample. A contract
  drafted by claude-sonnet-5-6 from a one-line goal matched the reference on 6 of 6 tables, 6 of 6
  keys, 2 of 2 quarantine rules and 4 of 4 sensitive tags, but found only 7 of its 14 invariants.
- **Chinook** (music store, 8,715 playlist tracks), into an empty target. claude-sonnet-5-6 drafted the
  contract and the target DDL for $0.23; a person reviewed and approved both. The local
  qwen2.5-coder:7b dry run failed (it never quarantined the orphan invoices), so the transforms were
  written by hand. Then the full load passed 60 of 60 checks, quarantined the 3 orphan invoices and
  their 9 lines, and became the first live schema.
- **MongoDB** (Pagila customers as 599 documents with 15,998 embedded payments). The reference contract
  passes all 16 checks. Amigo refuses a MongoDB login that can write.

## MigrationBench (preliminary)

The first benchmark results, 3 runs per dataset and track, are below. Only one hosted model has been
measured, which isn't enough to tell how well the tasks separate strong models. The table shows
passing runs out of runs counted. Method, failure kinds and next steps:
[bench/README.md](bench/README.md).

| Model | Track | demo-planted | chinook | pagila | pagila-mongo |
| --- | --- | --- | --- | --- | --- |
| claude-sonnet-5-6 (hosted) | transform | 3/3 | 3/3 | 3/3 | 3/3 |
| | e2e (drafts the contract too) | 2/3 | 3/3 | 3/3 | 3/3 |
| qwen2.5-coder:7b (local) | transform | 0/3 | 2/3 | 0/3 | 0/3 |
| | e2e | 0/3 | not run¹ | not run¹ | 0/3 |
| llama3.1:8b (local, incomplete) | transform | 0/3 | 0/3 | — | — |

¹ The drafting prompt doesn't fit the 16K context the local endpoints are configured with.

## Your own databases

    amigo init my-migration

creates a project folder with a documented checker config, a task
description, model endpoints, the target's DDL and a `.env` template.
[docs/config.md](docs/config.md) describes every file and setting.

Amigo installs from PyPI with the web UI built in (Python 3.12 or later), or
runs as a container image (both from v0.3.0):

    pip install amigo-migrate
    amigo init my-migration && cd my-migration
    amigo serve

For a MongoDB source, install the extra: `pip install "amigo-migrate[mongodb]"`.

Open http://127.0.0.1:8000 and choose **Set up Amigo**: enter the one-time
setup code that `amigo serve` printed, and choose the first admin's username
and password. That admin gets every role and adds everyone else on the Admin
page. There is no sign-up; the code means only the person who started the
server can create the first admin. You do this once per install, not per run.
On a machine with no browser, `amigo admin create-user --username you --role
admin --role operator --role approver --role viewer` does the same.

Amigo then opens the **Setup** page: connect the source, staging and target
databases (each with a Test button that also checks read-only roles really
can't write), choose and test a model, and check the tables. New run stays off
until that's done. [Getting started](docs/getting-started.md) walks through it
step by step.

Or with Docker, from the folder that holds `my-migration`:

    docker run -p 8000:8000 -v "$PWD/my-migration:/project" \
      -v amigo-data:/data ghcr.io/kunal768/amigo-migrate

The setup code is in the container's output (`docker logs <container>` if it
runs in the background). The image reads the project mounted at `/project`
and keeps runs, events and the audit log in the `/data` volume. Every command, API route and role is
listed in [docs/reference](docs/reference/), generated from the code.

## How it works

A run goes through six stages, the same ones the UI shows at the top of
each run: plan, sample, load, final check, approval and cutover.

1. The agent reads the source and target schemas and a task description,
   and writes one SQL transform per target table. Each transform converts
   one chunk of source rows.
2. The transforms run on a sample in a staging database, and the checker
   verifies the result. If a check fails, the agent gets masked feedback
   and tries again, up to three attempts.
3. The engine streams each chunk out of the source with `COPY`, transforms
   it into a shadow schema in the target, and verifies it before marking
   it done, all in one transaction. Chunks run in parallel, a ledger
   records each one, and a run that stops for any reason resumes from the
   first unfinished chunk.
4. Indexes and foreign keys are added, and the checker runs whole-table
   checks and invariants against the source.
5. An approver reviews the report and approves. The cutover swaps the
   shadow schema in with one rename, and rollback swaps it back.

The checker compares a hash of every row between the real source and the
shadow schema, compares row counts per chunk, checks that rows the
migration must reject were set aside rather than loaded or dropped, and
evaluates invariants such as "the number of customers with no email is
unchanged". Hashing happens in SQL, so no table is pulled into memory.
Its test suite includes planted transform mistakes that it must catch.

```mermaid
flowchart LR
  UI["Web UI"] --> API["API"]
  CLI["CLI"] --> ORCH
  API --> ORCH["Orchestrator<br/>stages, budgets, audit"]
  ORCH --> AGENT["Agent"]
  AGENT -->|"masked feedback only"| MODELS["Any OpenAI-compatible model"]
  ORCH --> ENGINE["Engine<br/>chunks, ledger, shadow schema"]
  ORCH --> CHECKER["Checker<br/>plain SQL, no model"]
  ENGINE -->|"read-only"| SRC[("Source")]
  ENGINE -->|"writes"| TGT[("Target")]
  CHECKER -->|"read-only"| SRC
  CHECKER -->|"read-only"| TGT
  ORCH --> CUT["Cutover and rollback"]
  CUT --> TGT
```

| A run that used up its attempts | The run page at phone width |
| --- | --- |
| ![A failed run: two attempts, both failed the sample check](docs/images/run-failed-checks.png) | ![The run page on a phone](docs/images/mobile-run.png) |

## Connecting models

Amigo uses one adapter for the OpenAI-compatible API, so it works with
Ollama, vLLM, LM Studio, or a gateway such as LiteLLM in front of hosted
models. Models that don't produce tool calls reliably can answer in plain
SQL blocks instead. Details: [docs/models.md](docs/models.md).

## Demo evaluation (amigo eval, December 2026)

`amigo eval --endpoint <name>` measures any endpoint on the evaluation suite
(the demo migration and repairs of the seven planted bugs) and shows the
results in the web UI: [docs/eval-suite.md](docs/eval-suite.md).

Dry runs of the demo migration with hosted models: every completed run since the
schema fix (demo-v2 to demo-v4). The full table, with providers, average
attempts and failure reasons, is in [docs/evaluation.md](docs/evaluation.md#results).

| Model | Mode | Runs passed | First-attempt passes | Avg tokens (in / out) | Est. cost per passing run |
|---|---|---|---|---|---|
| gpt-oss-120b | tools | 3/3 | 3 | 7,368 / 2,358 | $0.0041 |
| gpt-oss-120b | fenced | 5/5 | 3 | 2,979 / 2,095 | $0.0025 |
| gpt-oss-20b | tools | 4/5 | 3 | 11,441 / 10,262 | $0.0070 |
| gpt-oss-20b | fenced | 8/9 | 6 | 3,149 / 3,297 | $0.0019 |
| qwen3.8-27b | tools | 2/5 | 0 | 20,251 / 2,230 | $0.0628 |
| qwen3.8-27b | fenced | 3/5 | 1 | 9,573 / 1,763 | $0.0245 |
| Claude Sonnet 5.5 | tools | 3/3 | 3 | 3,294 / 1,499 | $0.0216 |
| Claude Sonnet 5.5 | fenced | 3/3 | 3 | 2,721 / 1,431 | $0.0197 |

Two full runs through cutover and rollback with gpt-oss-120b: both correct. The first run's record shows two failed checks that were mistakes in the evaluation script; see [docs/evaluation.md](docs/evaluation.md).

Costs are estimates at paid list prices as of 2026-12-15 ([Groq](https://console.groq.com/docs/models), [Google](https://aistudio.google.com/docs/pricing), [Anthropic](https://www.anthropic.com/pricing#api)); the Groq runs used free tiers; Gemini wasn't tested yet.

Runs on 2026-12-15 used the synthetic demo data. Harness fixes landed between
runs; the Claude runs came after all of them (demo-v4 only) and were billed
($0.12 for all six). Details, the problems the evaluation found and their
fixes: [docs/evaluation.md](docs/evaluation.md).

## Security

Read access is enforced by database roles, the checker never uses a model,
and the agent never sees the checker's expected mapping. Sensitive columns
never reach a model or an API response as values, and every action is
recorded with the user and role. Details: [docs/security.md](docs/security.md).

## Design decisions

Why chunks move with `COPY`, why the checker is plain code, why the expected
mapping is hidden from the agent, and why the task must state every rule the
checker enforces: [docs/design.md](docs/design.md).

## Roadmap

### Current limits

- One source table (or collection) per target table, though a collection
  can fan out into several tables. MongoDB collections need an integer `_id`
  ([docs/mongodb.md](docs/mongodb.md#limits-for-now)).
- The source must not change during a run. Rows written after their chunk
  was copied are missed, and the final check reports them as mismatches.
  Live sources need change data capture, which is planned.

### Next

- **MigrationBench, further:** more hosted and local models, a leaderboard and a report, and a rerun
  from a clean clone.
- **A MySQL source** and a GitHub Action that runs the checker in CI.
- **Approve hand-written contracts from the UI and API.** Today a contract written by hand, rather than
  drafted by a model, is approved with `amigo contract approve`.
- **More evaluation scenarios** for `amigo eval` than the demo migration,
  and published results for local models.
- **MongoDB, further:** ObjectId keys, quarantine rules and verify mode for
  document sources.

### Later

- Live migrations with change data capture.
- A second model that writes the expected mapping independently.
- Connectors for files (CSV, Parquet), DuckDB, cloud warehouses and APIs.
- Native adapters for Anthropic, Bedrock, Vertex and Azure OpenAI.
- Single sign-on.

## Development

    make test       # Python tests against the full seed (about 10 minutes)
    make test-ui    # UI unit tests
    make e2e        # browser tests, screenshots and accessibility checks
    make gates      # end-to-end checks of the seed data and the API
    make record     # re-record the two videos in docs/media/

The tests need the databases from `docker compose up -d --wait`. To use a
smaller seed, run `make demo-reset`, then
`AMIGO_SEED_SCALE=0.1 docker compose up -d --wait`. Test expectations are
derived from the seeded data, so the suite passes at any scale.

Setup, the rules for changing checks, and the build history are in
[CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in
[CHANGELOG.md](CHANGELOG.md). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).
