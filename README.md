<p align="center">
  <img src="docs/assets/logo.svg" width="72" alt="">
</p>

<h1 align="center">Amigo</h1>

<p align="center">
  <b>Verified data migrations, drafted by AI and approved by people.</b>
</p>

<p align="center">
  <a href="https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml"><img src="https://github.com/kunal768/amigo-migrate/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/amigo-migrate/"><img src="https://img.shields.io/pypi/v/amigo-migrate" alt="PyPI"></a>
  <a href="https://pypi.org/project/amigo-migrate/"><img src="https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue" alt="Python 3.12 to 3.14"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="Apache 2.0"></a>
</p>

<p align="center">
  <a href="https://kunal768.github.io/amigo-migrate/">Website and docs</a> ·
  <a href="docs/getting-started.md">Getting started</a> ·
  <a href="bench/README.md">MigrationBench</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

![From a one-line goal to a verified cutover: the model drafts the contract, a person edits and approves it, then a dry run, a full run, the cutover and a check](docs/media/c-goal-to-cutover.gif)

<p align="center"><sub>From a one-line goal to a verified cutover in 28 seconds, with no config file edited (<a href="docs/media/c-goal-to-cutover.mp4">MP4</a>). Recordings use synthetic demo data.</sub></p>

## Why Amigo

A model can write a migration's mapping and SQL in minutes. Knowing that it's right is the hard part:
one inner join where a left join belonged quietly drops rows, and nobody notices until a report is
wrong in production.

Amigo lets the model do the drafting and keeps it away from the proof. The model drafts, a person
approves, and a checker that never uses a model compares every chunk of the new data with the source.
Nothing goes live until the checks pass and a second person approves the cutover.

## How it works

```mermaid
flowchart LR
  G["One-line goal"] --> D["Model drafts<br/>the contract"]
  D --> R["Person reviews,<br/>second person approves"]
  R --> T["Model writes<br/>the transforms"]
  T --> C["Checker: counts, hashes,<br/>quarantine, invariants"]
  C -- "a check fails" --> T
  C --> A["Approver cuts over<br/>(one-step rollback)"]
```

1. **Describe** the migration in a line, such as "move customers and payments into `app`, amounts in
   integer cents, orphaned payments go to quarantine".
2. **Draft.** A model reads both schemas and a [profile](docs/profile.md) of the source (counts and
   shapes, never text values) and drafts the contract: tables, keys, column mappings, quarantine
   rules and invariants, each with a one-line reason. For an empty target it also drafts the tables.
3. **Review and approve.** A person edits the draft on the Review screen, and an approver who didn't
   ask for it approves it. The approved contract is hashed and locked, and runs refuse anything else.
4. **Run.** The model writes the transforms from the schemas and a task description, never from the
   contract it's graded on. Chunks load into a shadow schema, and each one is checked against the
   real source before it counts.
5. **Prove and cut over.** Whole-table checks and invariants run against the source. An approver
   swaps the shadow schema in with one rename, and rollback swaps it back.

## Quickstart

**Install** (Python 3.12 or later):

    pip install amigo-migrate
    amigo init my-migration && cd my-migration
    amigo serve

Open http://127.0.0.1:8000, enter the one-time setup code that `amigo serve` printed, and create the
first admin. The Setup page then walks you through connecting the databases, testing a model and
describing the migration. For a MongoDB source, install `"amigo-migrate[mongodb]"`.

**Or with Docker**, from the folder that holds `my-migration`:

    docker run -p 8000:8000 -v "$PWD/my-migration:/project" \
      -v amigo-data:/data ghcr.io/kunal768/amigo-migrate

The image is built for amd64 for now; on Apple silicon, add `--platform linux/amd64`.

**Or try the demo** from a checkout, with no model or API key (needs Docker,
[uv](https://docs.astral.sh/uv/) and Node 22 or later):

    make demo

It seeds about 1.1 million synthetic rows and runs a migration whose first attempt makes a planted
mistake, so you can watch the checker catch it and the retry pass. [The demo](docs/demo.md) explains
the scenario.

## Tested on real data

Public sample databases with planted bad rows: orphans, NULLs where a value is expected, messy text.

| Dataset | Result |
| --- | --- |
| **Pagila** (DVD rental, 16,055 payments) | From a one-line goal, claude-sonnet-5-6 drafted a contract that matched the hand-written reference on 6 of 6 tables and keys, 2 of 2 quarantine rules and 4 of 4 sensitive columns. It found 7 of 14 invariants, which is what the review step is for. |
| **Chinook** (music store, 7 tables, about 6,900 rows), into an empty target | claude-sonnet-5-6 drafted the contract and the target tables for $0.23, and a person approved both. The load passed 60 of 60 checks and quarantined the 3 orphan invoices and their 9 lines. |
| **MongoDB** (599 documents, 15,998 embedded payments) | The reference contract passes all 16 checks, and Amigo refuses a MongoDB login that can write. |

The model reads table structures and a profile, never the rows, so the cost of drafting depends on
the number of tables, not the number of rows. Details:
[docs/findings/real-data-test-2026-12.md](docs/findings/real-data-test-2026-12.md).

## MigrationBench (preliminary)

An open benchmark of how well models write data migrations, graded by the same checker against hidden
reference contracts. Passing runs out of runs counted, 3 per dataset and track:

| Model | Track | demo-planted | chinook | pagila | pagila-mongo |
| --- | --- | --- | --- | --- | --- |
| claude-sonnet-5-6 (hosted) | transform | 3/3 | 3/3 | 3/3 | 3/3 |
| | end to end | 2/3 | 3/3 | 3/3 | 3/3 |
| qwen2.5-coder:7b (local) | transform | 0/3 | 2/3 | 0/3 | 0/3 |
| | end to end | 0/3 | not run¹ | not run¹ | 0/3 |
| llama3.1:8b (local, incomplete) | transform | 0/3 | 0/3 | | |

¹ The drafting prompt doesn't fit the 16K context the local models ran with.

One hosted model isn't enough to show how well the tasks separate strong models; more results are on
the roadmap. Method and failure kinds: [bench/README.md](bench/README.md).

## Features

- **Sources and target:** PostgreSQL or MongoDB into PostgreSQL. Transforms in SQL, or in Python inside
  a locked-down container.
- **Models:** any OpenAI-compatible endpoint, including local models through Ollama. Data stays in
  your network unless you choose an external endpoint.
- **A checker with no model in it:** row counts, row hashes, quarantine and invariants, computed in
  SQL, plus a second checker written in Go that checks the first. [Verify mode](docs/verify.md) checks
  a migration another tool loaded.
- **Sensitive data:** tagged and personal-looking columns reach an external model as name and type
  only, and never appear as values in an API response.
- **People in charge:** roles, separation of duties, locked contracts and a full audit log.
- **Safe to stop:** chunked, resumable loads into a shadow schema, an atomic cutover and one-step
  rollback.
- **A web UI** for setup, review, watching runs live, reading failures and approving.

| A run waiting for approval | The run page at phone width |
| --- | --- |
| ![The pipeline stepper, the chunk grid and the approval bar](docs/images/run-awaiting-approval.png) | ![The run page on a phone](docs/images/mobile-run.png) |

## Documentation

The full docs are on the [website](https://kunal768.github.io/amigo-migrate/) and in
[docs/](docs/index.md):

- [Getting started](docs/getting-started.md), [drafting a contract](docs/drafting.md) and
  [reviewing and approving](docs/review.md)
- [Connecting models](docs/models.md), [MongoDB sources](docs/mongodb.md) and
  [Python transforms](docs/python-transforms.md)
- [Security](docs/security.md), [design decisions](docs/design.md) and
  [model results](docs/evaluation.md)
- Reference for the [command line](docs/reference/cli.md), the [HTTP API](docs/reference/api.md) and
  [roles](docs/reference/roles.md), generated from the code

## Roadmap

- **Now (0.3):** the model drafts the contract and the target tables, people approve, the checker
  proves. MigrationBench results are preliminary.
- **Next:** more models on MigrationBench with a leaderboard and a write-up, a MySQL source, a GitHub
  Action that runs the checker in CI, an arm64 Docker image, and approving hand-written contracts
  from the UI and API.
- **Later:** live migrations with change data capture, file and warehouse connectors, and single
  sign-on.

Current limits: one source table or collection per target table (a collection can fan out into
several), MongoDB collections need an integer `_id`, and the source must not change during a run.

## Contributing

Setup, tests and the rules for changing checks are in [CONTRIBUTING.md](CONTRIBUTING.md). Changes are
listed in [CHANGELOG.md](CHANGELOG.md). To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).
