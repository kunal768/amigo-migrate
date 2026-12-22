# Evaluating a model: `amigo eval`

`amigo eval` measures how well one model endpoint writes transforms, so you can choose an endpoint on evidence.
It runs the endpoint against a fixed set of tasks with known answers, several times each, and reports how often
the model produced transforms that pass the checker, after how many attempts, and at what cost in tokens, money
and time.

    amigo eval --endpoint groq-gpt-oss-120b
    amigo eval --endpoint local-ollama --task write --repeat 5 --output ollama.json
    amigo eval --list

Every run is a dry run: the model writes the transforms, the engine loads a sample into **staging**, and the
checker compares it with the source. Nothing is written to the target. Each run is an ordinary Amigo run
(started by `eval:<evaluation id>`), so its timeline, attempts and failed checks are on its run page.

[docs/evaluation.md](evaluation.md) is the report of the hand-run evaluation in December 2026 that came before this
command; its scripts (`scripts/eval_models.py`) handle several providers' daily quotas at once.

## The demo suite

`evals/demo.toml` holds the tasks. All of them use the demo migration on synthetic data
(`configs/demo_untagged.toml`, which has no tagged columns, so external endpoints may run it).

| Task | Kind | What the model has to do |
| --- | --- | --- |
| `write` | write | Write both transforms from the task description and the two schemas |
| `repair-null-emails` | repair | Fix a customers transform that drops customers with a NULL email |
| `repair-truncated-names` | repair | Fix a customers transform that cuts `full_name` to 50 characters |
| `repair-timezone` | repair | Fix a customers transform that treats New York local times as UTC |
| `repair-rounded-amounts` | repair | Fix an orders transform that rounds amounts to whole dollars |
| `repair-orphans-loaded` | repair | Fix an orders transform that loads orders with no customer |
| `repair-orphans-dropped` | repair | Fix an orders transform that drops those orders without recording them |
| `repair-chunk-boundary` | repair | Fix an orders transform whose chunk boundary is off by one |

The known answer is the checker config: a run passes when the sample passes every check. The seven repair tasks
start from the planted bugs in `tests/planted_bugs`, and the checker's own tests show that each one is caught. In
a repair task, attempt 1 is the given wrong SQL (with the correct transform for the other table), shown to the
model as its own earlier reply. The model's first own attempt then reads the checker's real findings on it, the
same feedback it would get after making that mistake itself. Attempts are counted from there, so a repair that
works straight away counts as one attempt.

## Options

| Option | Default | |
| --- | --- | --- |
| `--endpoint NAME` | the models file's `default_endpoint` | the endpoint to measure |
| `--task NAME` | every task | repeat for several |
| `--repeat N` | 3 | runs per task |
| `--mode tools\|fenced` | tools when the endpoint supports them | tool calls or fenced SQL |
| `--output FILE` | none | also write the results as JSON |
| `--yes` | off | run against a paid endpoint without asking |
| `--suite FILE` | `evals/<project name>.toml` | another suite |

**Paid endpoints.** When the endpoint has prices in `configs/models.toml`, `amigo eval` shows the expected cost
before it starts and asks for a yes. The estimate assumes about 8,000 input and 3,000 output tokens per attempt
and 1.5 attempts per run, which is close to what the December runs used. It also shows the most it can cost:
every run is held to the cost budget in the models file (`budgets.max_cost_usd`), so the total can't pass runs x
budget. Without a terminal (in CI, say) it refuses unless you pass `--yes`.

## Reading the results

The command prints one line per task and a total:

    task                         passed  1st try  attempts    tokens      cost
    write                           3/3        2       1.3     31234   $0.0123
    repair-timezone                 2/3        2       1.0     18821   $0.0071
    all                             5/6        4       1.2     50055   $0.0194

- **passed:** runs whose sample passed every check, out of the runs that counted.
- **1st try:** passing runs that passed on the model's first own attempt.
- **attempts:** the mean number of attempts in passing runs (lower is better; 1.0 means every pass was first time).
- **tokens and cost:** everything the runs used, failed runs included. The results also give the cost per passing
  run, which is the number to compare between a cheap model that fails often and a dear one that doesn't.

A run that the endpoint never answered (every attempt ended in a provider error, or the daily quota ran out)
is marked `unavailable` and left out of the pass rate: it says nothing about the model. The web UI shows every
evaluation under **Evals**, with each task's runs; each run links to its run page.

Compare results only when the suite fingerprint matches: it is a hash of the suite file and every file the tasks
use (checker configs, task descriptions, starting SQL), so a change to any of them shows.

## The results format (`amigo-eval/1`)

The JSON written by `--output`, and kept in the state database, has this shape. New fields may be added within
`amigo-eval/1`; a change to an existing field gets a new format name.

```json
{
  "format": "amigo-eval/1",
  "id": "eval-3f2a9c1b7d4e",
  "amigo_version": "0.2.0",
  "suite": {"name": "demo", "fingerprint": "sha256 hex", "max_attempts": 3},
  "endpoint": {"name": "groq-gpt-oss-120b", "model": "openai/gpt-oss-120b", "provider": "api.groq.com",
               "locality": "external", "prices_usd_per_million_tokens": {"input": 0, "cached_input": 0, "output": 0}},
  "mode": "tools",
  "repeat": 3,
  "started_by": "local-cli",
  "started_at": "2026-12-22T09:00:00+00:00",
  "finished_at": "2026-12-22T09:14:10+00:00",
  "complete": true,
  "summary": {"runs": 24, "counted": 24, "passed": 22, "pass_rate": 0.9167, "first_attempt_passes": 17,
              "mean_attempts_when_passed": 1.32, "tokens": {"input": 180000, "output": 61000},
              "cost_usd": 0.0, "cost_per_pass_usd": 0.0, "wall_seconds": 850.2, "unavailable": 0},
  "tasks": [
    {"name": "write", "kind": "write", "description": "...", "covers": ["name split", "..."],
     "summary": {"...": "as above, for this task"},
     "runs": [
       {"index": 1, "run_id": "mig-...", "outcome": "passed", "attempts": 2,
        "attempt_results": [{"attempt": 1, "failure": null, "failed_checks": ["orders.content_hash"]},
                            {"attempt": 2, "failure": null, "failed_checks": []}],
        "malformed_calls": 0, "model_calls": 4, "tokens": {"input": 9800, "output": 3100}, "cost_usd": 0.0,
        "wall_seconds": 41.0, "failure_reason": null, "given_first_attempt": false}
     ]}
  ]
}
```

`outcome` is `passed`, `failed` or `unavailable`. `attempt_results` lists the model's own attempts only; a
repair task's given attempt is not in it. `complete` is false when the evaluation was interrupted (Ctrl-C) before
every run finished; the runs that did finish are kept.

## Writing a suite for your own migration

A suite is a TOML file. Paths are relative to the project folder.

```toml
[suite]
name = "accounts"
description = "The accounts migration"
config = "configs/migration.toml"
task = "tasks/migration.md"
max_attempts = 3

[[tasks]]
name = "write"
description = "Write the transforms"

[[tasks]]
name = "repair-currency"
description = "Fix a transform that drops the currency"
start_from = { accounts = "evals/accounts/currency-dropped.sql" }
```

`start_from` must give a transform for every table in the config. A task can also set its own `config` and `task`.
Run it with `amigo eval --suite evals/accounts.toml`. Use synthetic or masked data for an external endpoint: a
config with tagged columns can only be run on an endpoint marked `internal`, as for any run.

## Published results

The hosted-model results from December 2026 are in [docs/evaluation.md](evaluation.md#results); they were measured
with the scripts that came before this command, on the `write` task only. No `amigo eval` results for the default
local model (`local-ollama`, qwen2.5-coder:7b) are published yet: they need a machine running Ollama.
