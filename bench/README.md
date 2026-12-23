# MigrationBench

Datasets, hidden reference contracts and a runner for measuring how well a model drafts and carries out
a data migration. Amigo's checker grades every run; no model grades another.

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
- `runner.py`: the benchmark runner, the same as `amigo bench` (the code is in `amigo/bench/`).
- `results/<dataset>/<track>/<endpoint>-<date>.json`: one result file per model, dataset and track. Runs set
  aside because of a fault in the bench, not the model, are kept in `results/invalid/` with the reason.
- `check_reference.py`: runs a dataset's reference transforms through the real chunk engine (full
  load into staging), then the final check, prints the checks and timings as JSON, and rejects the
  load to free the shadow schema.

## Running it

You need Docker, [uv](https://docs.astral.sh/uv/) and, for local models, [Ollama](https://ollama.com).
From a fresh clone:

    cp .env.example .env     # connection settings for the compose databases; add API keys here if any
    uv sync
    docker compose --profile mongo up -d --wait
    make bench-load          # all four datasets; AMIGO_SEED_SCALE applies to demo-planted
    make bench-reference     # every reference contract must pass every check

`pagila-mongo` needs `SOURCE_MONGODB_URI` in the environment or `.env` (see `.env.example`).
`make test` runs the demo-planted reference check and static checks on the other three
(`tests/test_bench_reference.py`).

## Method

### Tracks

- **transform**: the reference contract is given. The checker uses it; the model sees only the source
  and target schemas and `datasets/<name>/task.md`, through the transform agent's usual prompt, and
  writes one SQL statement per target table.
- **e2e**: the model first drafts the contract (Amigo's drafter) from the schemas, the source profile
  and `task.md` as the goal. A separate transform run then writes transforms for the drafted contract,
  seeing only the drafted task description, as in a real project.

### Grading

A transform run is an ordinary Amigo dry run: up to 3 attempts, each loading a sample into staging
and checking it against the run's contract (the reference in the transform track, the draft in e2e),
with the checker's findings fed back. When an attempt passes, its transforms are **loaded in full into
staging and checked against the hidden reference contract** (every row count, content hash,
quarantine set, invariant, index and foreign key). A run passes only if that final check passes. The
load is then rejected, so the next run starts from a clean staging database.

The e2e track is also graded on how close the draft is to the reference (`amigo/bench/compare.py`):
reference tables the draft loads; keys right; quarantine rules found (on a Postgres source, a rule only
counts when both conditions pick the same source rows, compared by count and an md5 of the keys
computed in SQL); invariants found (one on the same target tables with the same expected value); and
recall and precision of the reference's sensitive tags.

### Measures

Per dataset, track and model: **pass@1** and **pass@3** (the unbiased estimator
`1 - C(n-c, k) / C(n, k)` over n counted runs with c passes), mean attempts, input and output tokens,
cost at the endpoint's prices, wall time, and how runs failed, in the checker's terms: `row_count`,
`hash`, `quarantine`, `invariant`, `constraint`, or why no transform reached the final check
(`refused` by the data-exposure policy, `malformed` answers, `sql_error`, `missing_table`,
`engine_error`, `draft_invalid`, `draft_too_large` when the drafting prompt and the longest answer don't
fit the endpoint's context window, `budget_exceeded`, `attempts_exhausted`). A run where the endpoint
never answered usefully (quota, outage, or a drafting prompt over a free tier's tokens-per-minute limit,
`rate_limit`) is `unavailable` and counted for neither side. A model too slow to answer within the
request timeout fails (`timeout`). An e2e run whose drafting prompt and longest answer don't fit the
endpoint's context window is **not run** (`draft_too_large`, for example "not run: 16K context limit")
and also counted for neither side. A draft whose own SQL doesn't run on the source fails
(`draft_sql_error`).

### Fairness

Every model gets the same prompts and tools (tool calls when the endpoint supports them, fenced SQL
otherwise, as in any Amigo run), the same 3 attempts, the same per-run budget (400,000 tokens, $2.00,
one hour), the same drafting budget ($1.00) and temperature 0.2; run *i* sends seed *i* (providers that
ignore seeds still get the temperature). A model that refuses a temperature (claude-sonnet-5-6 answers
"deprecated for this model") runs at its own default, and its result file says `temperature: null`. Every result file records the Amigo version, the model, the
endpoint's provider and kind (`local` or `hosted`, `internal` or `external`), the date, the seeds and
the dataset's **fingerprint**: a SHA-256 over every file of the dataset and its reference. Results are
comparable only with the same fingerprint. Under `prompts`, it also records the SHA-256 of the drafter's
system prompt (for the dataset's source kind) and of the transform agent's system prompt with its tool
definitions (for the endpoint's mode, tools or fenced): the fixed instructions every model gets. The
rest of each prompt (task, schemas, profile) comes from the dataset. A local (`internal`) endpoint sees
the profile's statistics for every column, a hosted one the stripped profile (CLAUDE.md), so the e2e
drafting prompt differs between the two by design.

The datasets are public sample data (Pagila, Chinook) and Amigo's synthetic demo, none of it about
real people. So that hosted models can be measured, `amigo bench` drops the reference's (or the
draft's) sensitive tags, in memory, for an endpoint not marked `internal`, and the result file says
`tags_stripped: true` (CLAUDE.md allows this for these datasets only). Local endpoints keep the tags.
Sensitive-tag recall is graded against the real tags either way.

## Running the benchmark

    docker compose --profile mongo up -d --wait
    make bench-load                           # load the four datasets
    make bench-reference                      # every reference must pass: the bench itself is sound
    uv run amigo bench --model <endpoint>     # every dataset, both tracks, 3 runs each

For a local model, start Ollama with a 16K context (the context `configs/models.toml` declares for the
local endpoints) and pull the model first:

    OLLAMA_CONTEXT_LENGTH=16384 ollama serve &
    ollama pull qwen2.5-coder:7b              # endpoint local-ollama; llama3.1:8b is local-llama
    AMIGO_SEED_SCALE=0.1 uv run amigo bench --model local-ollama

`--model` names an endpoint in `configs/models.toml` (or `--models FILE`); see
[docs/models.md](../docs/models.md) for local models through Ollama and hosted ones. `--task <dataset>`
and `--track transform|e2e` narrow it down; `--runs N` sets the runs per dataset and track. A priced
endpoint shows the expected cost and asks first (`--yes` skips the question). Results go to
`bench/results/` (or `--out DIR`).

`demo-planted` is generated at `AMIGO_SEED_SCALE` (1: about a million orders; 0.1 for a quick run), and
its result files record the scale: compare them only at the same one. The other datasets have a fixed
size.

## Results (preliminary)

These are first results, from 2026-12-23, at `AMIGO_SEED_SCALE=0.1`, with 3 runs per dataset and track.
Only one hosted model has been measured so far. That isn't enough to say how well the tasks separate
strong models from each other. The result files are in `results/`.

Passing runs out of runs counted. "Not run" means the drafting prompt doesn't fit the 16K context
the local endpoints are configured with.

| Model | Endpoint | Track | demo-planted | chinook | pagila | pagila-mongo |
| --- | --- | --- | --- | --- | --- | --- |
| claude-sonnet-5-6 | hosted, external (tags dropped) | transform | 3/3 | 3/3 | 3/3 | 3/3 |
| | | e2e | 2/3 | 3/3 | 3/3 | 3/3 |
| qwen2.5-coder:7b | local, Ollama | transform | 0/3 | 2/3 | 0/3 | 0/3 |
| | | e2e | 0/3 | not run: 16K context limit | not run: 16K context limit | 0/3 |
| llama3.1:8b (**incomplete**) | local, Ollama | transform | 0/3 | 0/3 | — | — |
| | | e2e | — (see below) | not run: 16K context limit | — | — |

- claude-sonnet-5-6: 24 runs, $2.04. Its one failure (demo-planted e2e) was a content hash. In all 12
  e2e drafts it found every reference table, key, quarantine rule and sensitive tag, but only part of the
  reference invariants: 3 to 5 of 7 (demo-planted), 6 to 8 of 12 (chinook), 6 to 7 of 14 (pagila) and
  6 of 9 (pagila-mongo).
- qwen2.5-coder:7b: transform failures were mostly SQL errors and content hashes. Its demo-planted and
  pagila-mongo drafts were invalid (wrong column types, unknown collection names).
- llama3.1:8b is **incomplete**: it covers 1 of 4 datasets in full (demo-planted transform) plus the
  chinook transform track and the chinook e2e track (not run), and the run was stopped there. Its
  demo-planted e2e pair has no result file: the pair crashed before its results were recorded. Run 1's
  draft timed out and run 2's was invalid; those two runs appear only in the run log
  (`docs/findings/pivot-log.md`), not in `results/`. Then run 3's draft passed validation with an
  expression Postgres rejects, and the uncaught SQL error ended the whole pair (now recorded as
  `draft_sql_error`, see above).

### Next steps

- Free-tier hosted models (groq-gpt-oss-120b, groq-gpt-oss-20b, gemini-4-hydrogen), both tracks; they
  weren't run for this release.
- The rest of llama3.1:8b (pagila, pagila-mongo, demo-planted e2e).
- A rerun of one local model from a clean clone, following this README, to check the numbers match
  within the run-to-run spread. Not done yet.
- More hosted models, so the results can say whether the tasks separate strong models.
