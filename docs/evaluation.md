# Model evaluation

In December 2026 Amigo's demo migration was run against hosted models on free tiers, to see how well real models plan
it, and to find problems in the harness that the fake model used in tests could not show. The evaluation found two
spec gaps, three harness bugs and two feedback gaps. Each was fixed before the next round of runs. This page gives
the results, then each problem with its evidence and fix.

## Setup

- **Migration:** the demo migration (`legacy` → `app`, 2 tables), with `configs/demo_untagged.toml` on the
  synthetic demo data, and the default `masked` exposure policy.
- **Runs:** dry runs. The model plans, the transforms run on a sample in staging, and the checker compares the sample
  with the source; nothing is written to the target. Each run allows 3 attempts.
- **Full runs:** two full runs with gpt-oss-120b in tools mode went on through the full load, the final check,
  approval, cutover and rollback.
- **Modes:** `tools` (the model submits each transform through a tool call) and `fenced` (the model answers with
  fenced SQL blocks).
- **Models:**
  - Groq: `openai/gpt-oss-120b`, `openai/gpt-oss-20b` and `qwen/qwen3.8-27b`, each with 8K tokens per minute and
    200K tokens per day.
  - Google: `gemini-4-hydrogen`, with 20 requests per day.
- **Tools:** `scripts/eval_models.py` runs the dry runs. It is resumable and keeps each model within its provider's
  daily limits. `scripts/eval_full_run.py` does a full run. Raw results go to `eval/results/` and are not committed.

## Results

Dry runs only: every completed run since the schema fix (demo-v2, demo-v3 and the demo-v4 runs done so far).

| Model | Provider | Mode | Runs passed | First-attempt passes | Avg attempts | Main failure reasons |
|---|---|---|---|---|---|---|
| gpt-oss-120b | Groq | tools | 3/3 | 3 | 1.00 | none |
| gpt-oss-120b | Groq | fenced | 5/5 | 3 | 1.40 | none (2 runs needed a second attempt) |
| gpt-oss-20b | Groq | tools | 4/5 | 3 | 1.60 | the same SQL error 3 times (`RETURNING id` on the quarantine insert), before error feedback gave the line |
| gpt-oss-20b | Groq | fenced | 8/9 | 6 | 1.44 | the same SQL error 3 times (`RETURNING src.id`), before error feedback gave the line |
| qwen3.8-27b | Groq | tools | 2/5 | 0 | 2.80 | 3 attempts lost to a retry bug (fixed); a name split that drops the third word; text-times-integer on amounts |
| qwen3.8-27b | Groq | fenced | 3/5 | 1 | 2.60 | orders written only to the quarantine table; invented syntax (`ATTIMEZONE`); wrong casts |

Two full runs through cutover and rollback with gpt-oss-120b: both correct. The first run's record shows two failed checks that were mistakes in the evaluation script (see [Full runs](#full-runs)).

"Avg attempts" counts every run, passed or failed; a failed run used all 3. Gemini is pending: both of its rounds so
far ran out of the daily quota on HTTP 503 ("high demand") responses before any answer arrived (see
[Providers](#providers)).

Fixes landed between the runs (next section), so the rows mix harness versions. gpt-oss-20b's two failed runs came before
fix 5, and qwen lost 3 attempts in demo-v2 to problem 2 before fix 2.

### Full runs

Two full runs with gpt-oss-120b in tools mode, both planned on the first attempt and both correct:

| | `mig-0c0b26429f34` | `mig-1f503f0a74c0` |
|---|---|---|
| Plan | attempt 1, 6,285 tokens | attempt 1, 7,088 tokens |
| Load | 99,005 customers, 999,162 orders | 99,005 customers, 999,162 orders, 111 chunks in 25 s |
| Final check | 14 of 14 passed | 14 of 14 passed |
| Cutover, rollback | DONE, then ROLLED_BACK | DONE in 0.01 s, ROLLED_BACK in 0.02 s |
| Script's record | 2 checks failed (script mistakes, below) | every check passed |

**Why the first run's record shows two failed checks.** `scripts/eval_full_run.py` checks the live schema after
each step. Two of its checks were wrong, not the run:

- **"Live `app` untouched by the load"** compared the list of `app*` schemas before and after. A load always creates
  the shadow schema `app_next`, so the list always changes.
- **"The original `app` is back"** required the schema's comment to be unchanged. Rollback writes its own audit
  comment on the restored schema ("restored by rollback of amigo run …").

The database showed the run was correct:
- **Restored `app`:** the original schema object (OID 23464) with its original rows.
- **Migrated schema:** set aside as `app_next` (OID 23528), holding the 999,162 migrated orders.
- **Run states:** every state from PLANNING to ROLLED_BACK was recorded.

The script now compares the schema's OID and rows, and requires rollback's comment to be present. The run was then
repeated (`mig-1f503f0a74c0`), and every check passed. Both records are in the raw results.

## Rounds

| Round | Harness | Runs | Result |
|---|---|---|---|
| demo-v1 | v0.1.0 | 4 (gpt-oss-120b) | 2/4, each on the last attempt. Found problem 1, which would fail every model the same way, so the round was stopped. Not in the results above. |
| demo-v2 | + fix 1 | 14 Groq runs | 10/14. Found problems 2–6. qwen was stopped by problem 2 after 2 runs. |
| demo-v3 | + fixes 2–6 | 13 Groq runs (5 deferred by quota) | 10/13; every failure a model limitation. Found problem 7 (dotted names). |
| full runs | + fixes 2–6 | 2 (gpt-oss-120b, tools) | both correct through cutover and rollback ([Full runs](#full-runs)); not in the table above |
| demo-v4 | + fix 7 | 5 Groq runs so far | 5/5; still running as daily quotas allow |

Per model:

| Model | Mode | demo-v2 | demo-v3 | demo-v4 so far |
|---|---|---|---|---|
| gpt-oss-120b | tools | 3/3, avg 1.00 | deferred | waiting for quota |
| gpt-oss-120b | fenced | 3/3, 1.67 | 2/2, 1.00 | waiting for quota |
| gpt-oss-20b | tools | 2/3, 2.00 | 2/2, 1.00 | waiting for quota |
| gpt-oss-20b | fenced | 2/3, 1.67 | 3/3, 1.33 | 3/3, 1.33 |
| qwen3.8-27b | tools | 0/2, 3.00 (stopped by problem 2) | 2/3, 2.67 | waiting for quota |
| qwen3.8-27b | fenced | not run | 1/3, 2.33 | 2/2, 3.00 |

## Problems found and fixed

### 1. The model was shown the wrong target schema (spec gap; demo-v1)

- **Evidence:** the prompt showed the live schema `app`, with the bare type `order_status`. Transforms write into the
  shadow schema `app_next`, where neither `order_status` nor `app.order_status` resolves. gpt-oss-120b failed on
  `type "order_status" does not exist` and then on `app.order_status`. Only 2 of 4 runs passed, each on the last
  attempt.
- **Fix:** the target is shown as the run sees it: `app_next`, with every type and foreign-key target qualified
  (`app_next.order_status`, `REFERENCES app_next.customers(id)`). A regression test type-checks a transform written
  only from what the prompt shows.

### 2. Per-minute rate limits were treated as oversized requests (harness bug; demo-v2)

- **Evidence:** Groq's 429 for its output-tokens-per-minute limit begins "Request too large". Amigo failed the attempt
  as `request_too_large` with no retry. qwen3.8-27b lost 3 of its 6 attempts this way, and its runs were stopped.
- **Fix:** only a request larger than the whole per-minute limit fails without a retry: HTTP 413, or a 429 whose
  requested tokens exceed the limit. Every other 429 is retried, honouring `Retry-After`, the body's retry delay and
  `x-ratelimit-reset-*`. HTTP 503 has its own retry cap and backoff. Retries count toward the run's wall-clock budget,
  but they are not malformed calls or failed attempts. In demo-v3, qwen's per-minute 429s were all retried.

### 3. A tool call the endpoint rejected ended the attempt (harness bug; demo-v2)

- **Evidence:** gpt-oss-20b called a tool named `submit_transform<|channel|>commentary`. Groq answered HTTP 400
  `tool_use_failed`, and Amigo ended the attempt as a model error.
- **Fix:** an endpoint-rejected tool call counts as one malformed call. The model is told the call was invalid, and
  the attempt continues, up to the malformed-call limit.

### 4. Provider error text reached prompts and run details (harness bug; demo-v2)

- **Evidence:** a raw provider error body, which included the account's organization ID, was stored in run events
  and shown in run details.
- **Fix:** the adapter maps every provider error to a category and an HTTP status (`HTTP 429 rate_limited`,
  `HTTP 503 unavailable`, `HTTP 400 tool_call_rejected`, …). The provider's text never leaves `amigo/models/`. Tests
  check 10 error shapes, each carrying an organization ID and a billing link, against the exception, the prompts, the
  events and the attempt result.

### 5. SQL error feedback didn't say where the error was (feedback gap; demo-v2)

- **Evidence:** gpt-oss-20b failed two runs by repeating one mistake (`RETURNING id`, `RETURNING src.id`) on all 3
  attempts. It was shown only `column "id" does not exist` or `missing FROM-clause entry for table "src"`, with no
  position.
- **Fix:** feedback now gives the line number, that line of the model's own SQL, and Postgres's hint. For example:
  "At line 15 of your transform: `RETURNING id AS orphan_id`". `DETAIL` is still removed, because it can quote a whole
  row ("Failing row contains (…)").
- **Result:** in demo-v3 and demo-v4, gpt-oss-20b fixed each SQL error it made on its next attempt.

### 6. A transform with two statements reached the database (spec gap; demo-v2)

- **Evidence:** gpt-oss-120b's first fenced attempt put two statements in one table's transform. Postgres rejected it
  with `cannot insert multiple commands into a prepared statement`, which doesn't say what to do instead.
- **Fix:** a submission is checked for statements, ignoring `;` inside strings, comments, quoted identifiers and dollar
  quotes. More than one is rejected at once, with an error stating the rule: one statement per table, with quarantine
  writes in a data-modifying CTE.

### 7. Names and values in SQL errors were told apart by their shape (feedback gap; demo-v3)

- **Evidence:** qwen3.8-27b referenced `amigo_landing.customers_customerid_placeholder`. It was shown
  `relation [46 chars: letters, punctuation] does not exist`, because a quoted name with a dot was masked like data.
  The reverse also held: a lowercase one-word value that Postgres quotes in an error (such as `"jose"`) was shown,
  because it looked like a name. Tagged columns were never affected, since their values never reach a prompt.
- **Fix:** quoted text in an error is shown only if it exactly matches one of these:
  - a name from the run's catalog: a schema, table, column, type or constraint, bare or qualified, for the source,
    `app_next` and `amigo_landing`;
  - a name the model wrote in its own SQL, outside strings and comments.

  Everything else is masked. demo-v4 is the first round with this rule.

## Failures that were the model's

After the fixes, every failed run was a model limitation: the feedback named the problem, and the model didn't fix it
within 3 attempts. For example:
- **qwen3.8-27b:**
  - It dropped the third word of a full name in all three attempts, while the samples showed it.
  - It wrote the orders transform so that it inserted only the quarantine rows ("9,990 fewer rows than the source").
  - It invented syntax (`ATTIMEZONE 'UTC-0'`).
  - It multiplied a text amount by 100 without a cast.
- **gpt-oss models:** since fix 5, each of their failed first attempts was a SQL error, fixed on the next attempt.

## Providers

- **Groq:**
  - The free tier allows 200K tokens per model per day. A tools run used about 8–23K tokens on average and a fenced
    run about 5–11K.
  - The runner reserves room for a worst-case run before starting one, so a round of 18 runs takes more than one day.
  - No Groq endpoint asked for billing details.
- **Gemini** (`gemini-4-hydrogen`):
  - The free tier allows 20 requests per day, and HTTP 503 responses count toward it.
  - In both rounds it was tried, every request got a 503 ("high demand") until the daily quota ran out. No Gemini run
    has completed yet, so it is pending.

## Reproducing

```sh
export GROQ_API_KEY=... GEMINI_API_KEY=...   # never in a file
uv run python scripts/eval_models.py --plan demo-v4 --per-endpoint --fenced-first --wait-for-quota
uv run python scripts/eval_models.py --status --plan demo-v4
uv run python scripts/eval_full_run.py --endpoint groq-gpt-oss-120b
```
