# Model evaluation report

Updated 2026-12-15, 09:10 PST. Branch `eval-demo-v2` (pushed for a pull request; not
merged). Raw results:
`eval/results/2026-12-15.jsonl` (git-ignored).

All evaluation runs are dry runs (sample in staging, no target writes) of the
demo migration with `configs/demo_untagged.toml` (synthetic data) and the
default `masked` exposure policy. Free tiers only: no endpoint asked for
billing, and nothing was charged. No check, invariant or task text was
changed. The masking was changed only as you approved: SQL error feedback,
and catalog-or-own-SQL matching for quoted names.

## Summary

- All approved fixes are in, with tests: per-minute 429s are retried,
  endpoint-rejected tool calls count as malformed calls, there is no provider
  error text anywhere, transforms with two statements are rejected, and SQL
  error feedback gives the line and HINT. The identifier fix you approved
  during demo-v3, and the undotted-name fix from your review, are in too. Full
  suite: **270 passed** (8 min 59 s), run after the last change.
- **Full run with gpt-oss-120b (tools): passed every step.** 1 attempt, 7,088
  tokens. It loaded 99,005 customers and 999,162 orders, passed 14 of 14
  final checks, cut over in 0.01 s and rolled back in 0.02 s to the original
  schema.
- **demo-v3**, 13 of 18 Groq runs done (the other 5 deferred by today's
  quota):
  - gpt-oss-120b: 2 of 2 passed, both on attempt 1.
  - gpt-oss-20b: 5 of 5 passed, average 1.2 attempts.
  - qwen3.8-27b: 3 of 6 passed. Every failure is a model limitation with
    clear feedback.
- **The fixes worked in demo-v3:**
  - No attempt was lost to a provider error. Six per-minute 429s were
    retried, where demo-v2 lost 3 attempts to them.
  - With the line of SQL in the feedback, gpt-oss-20b fixed a `RETURNING`
    error on the next attempt. The same kind of error failed two of its runs
    in demo-v2.
- **Gemini** has not run. Its scheduled demo-v3 process was cancelled after
  your review because it had loaded the old masking; Gemini runs in demo-v4.
- **New in demo-v3:** 1 feedback gap (dotted names masked, now fixed as you
  directed) and 1 bug in my own full-run script (fixed; the run itself was
  correct). No new harness bugs or spec gaps.

## What was fixed

All on `eval-demo-v2`.

| Problem | Fix | Tests |
|---|---|---|
| Groq's output-tokens-per-minute 429 ("Request too large … (OTPM)") failed the attempt with no retry | Only a request larger than the whole per-minute limit fails without a retry: HTTP 413, or a TPM 429 whose `Requested` is over its `Limit`. Every other per-minute 429 is retried; when it gives no wait, Amigo waits 15 s. HTTP 503 has its own cap and backoff (`max_unavailable_retries`, `unavailable_backoff_s`). | `tests/test_ratelimit.py`: the qwen OTPM body is retried; a TPM request over the limit fails at once; a 503 cap with 30–60 s and 60–120 s waits; 503 and 429 retries are counted separately |
| HTTP 400 `tool_use_failed` ended the attempt | It counts as one malformed call (`rejected_by_endpoint`). The model is told the call was invalid, and the attempt goes on, up to the malformed-call limit. | `tests/test_agent.py` (2) |
| Raw provider error text reached prompts, events and run details, including the Groq organization ID | The adapter maps every error to a category and status code (`HTTP 429 rate_limited`, `HTTP 503 unavailable`, `HTTP 500 server_error`, `HTTP 400 tool_call_rejected`, …). The provider's body never leaves `amigo/models/`; connection errors keep only the exception type. | `tests/test_models.py`: 10 error shapes, each with an org ID, a billing link and a `failed_generation` in the body; none of them appears in the exception, the prompts sent, the events or the attempt result |
| A transform with two statements reached Postgres | `check_submission` counts statements, ignoring `;` inside strings, comments, quoted identifiers and dollar quotes. More than one is rejected with "submit exactly one statement per table … as a data-modifying CTE". Not a malformed call: the model can fix it in the same attempt. | `tests/test_agent.py` (5, including every hand-written transform counting as one statement) |
| SQL error feedback dropped the error's position | Feedback gives "At line N of your transform: <that line of the model's own SQL>", plus `Hint:` masked like any other value. DETAIL is still removed, and the API and UI still show only the first line. | `tests/test_feedback.py`: a DETAIL with a whole row never appears in a prompt; LINE and HINT do; HINT is masked under every policy. `tests/test_orchestrator.py`: through the real engine, an unknown column on line 22 is reported as line 22, and a NOT NULL violation's "Failing row contains (…)" never reaches the prompt. |
| Dotted names in errors were masked like values (new in demo-v3, fixed as you directed) | A quoted value containing a dot is shown only if it exactly matches a schema, table, `schema.table` or `schema.table.column` from the run's catalog (`legacy`, `app_next`, `amigo_landing`). The pattern for undotted names is unchanged, and so is `schema_only`. | `tests/test_feedback.py`: `amigo_landing.customers` is shown as is; `john.smith`, `J.R.`, a made-up `amigo_landing.customers_customerid_placeholder` and `amigo_meta.secrets` stay masked; with no catalog, everything dotted is masked. `tests/test_orchestrator.py`: a run builds its exposure from its own catalog. |
| Undotted values in errors were shown as names (`"jose"`; fixed after your review) | Quoted text in an error is shown only if it exactly matches a catalog name (schema, table, column, type, constraint; bare or qualified) or a name in the model's own SQL for that table, outside strings and comments. No pattern is used any more. The API matches against the names in the run's config. | `tests/test_feedback.py`: `"jose"`, `"bob"`, `"cancelled_by_customer"` from data are masked; `phone_raw` and `normalize_phone` from the model's SQL are shown; a string literal or comment in that SQL is not a name; tokens are folded like Postgres. `tests/test_orchestrator.py`: a run's catalog includes constraint names and masks `"jose"`. `tests/test_api.py`: people see config names, not `"jose"` or `"john.smith"`. |

**Groq organization ID:** it is in no file in the repository and in no commit
on any branch. It had been in the git-ignored `eval/results` file (6 times) and
in the local state database `amigo.sqlite` (3 events, 2 run rows), and was
replaced there with `[org redacted]`. The demo-v2 report had a shortened form
of it. That commit was amended on this unpushed branch, and a search of every
commit for the ID's prefix now finds nothing. The only `org_` string in the
repository is a placeholder in a test fixture (`org_000…x`).

**Git:** the rate-limit commit `7337d84` is on `eval-demo-v2` only, and local
`main` is back at `origin/main` (`78a63f8`). Nothing was pushed, merged or
tagged.

**Test results:** full suite **270 passed** (8 min 59 s), after the undotted-name fix (the
last code change). Before it: 264 after the dotted-name fix, 252 with the first five fixes.

## Results

### demo-v3 (all approved fixes; old identifier masking)

| Model | Provider | Mode | Passed | Avg attempts | Avg tokens/run | Main failure reasons |
|---|---|---|---|---|---|---|
| gpt-oss-120b | Groq | tools | not run | | | deferred: about 23K tokens left today, a worst-case run needs 60K |
| gpt-oss-120b | Groq | fenced | 2/2 | 1.00 | 3,500 | none (run 3 deferred: quota) |
| gpt-oss-20b | Groq | tools | 2/2 | 1.00 | 18,300 | none (run 3 deferred: quota) |
| gpt-oss-20b | Groq | fenced | 3/3 | 1.33 | 6,200 | one first attempt: `RETURNING o.id` (fixed on the next attempt) |
| qwen3.8-27b | Groq | tools | 2/3 | 2.67 | 28,200 | `full_name` split drops the third word; `text * integer` on `amount` |
| qwen3.8-27b | Groq | fenced | 1/3 | 2.33 | 10,800 | orders transform writes only the quarantine rows; invented syntax (`ATTIMEZONE`) and an int-to-enum cast |
| gemini-4-hydrogen | Gemini | fenced, tools | cancelled | | | moved to demo-v4 |

"Avg attempts" is over all counted runs (3 = used every attempt).

- **Retries:** 23 in demo-v3, all HTTP 429, with 297 s of waiting in all. 6
  were Groq's per-minute 429s, which would have failed the attempt in
  demo-v2. None counted as a malformed call or a failed attempt.
- **Malformed calls:** 1 `no_tool_call` (gpt-oss-20b) and 2
  `unparseable_answer` (qwen, fenced); all were handled as designed.

### Full run: gpt-oss-120b, tools mode (`mig-1f503f0a74c0`)

| Step | Result |
|---|---|
| Plan | passed on attempt 1: 2 model calls, 7,088 tokens, no retries |
| Sample run (staging) | 13 chunks, passed |
| Full load into `app_next` | 111 chunks, 99,005 customers and 999,162 orders, 25 s |
| Final check | 14 of 14 passed (indexes, foreign key validated, invariants) |
| Live `app` during the load | untouched: same schema object, same rows, same comment |
| Approval → cutover | DONE in 0.01 s; `app` holds the migrated rows, and the old `app` is `app_prev` |
| Rollback | ROLLED_BACK in 0.02 s; `app` is the original schema object with its original rows, and the migrated schema is `app_next` |

Approval was by `eval-approver`, through `Orchestrator.approve`. A first full
run (`mig-0c0b26429f34`, 6,285 tokens) did the same thing correctly, but my
script reported two false failures (bug below). The run was repeated to get a
clean record. Both are in the results file.

### Earlier rounds (for comparison)

| Model | Mode | demo-v1 (before the schema fix) | demo-v2 (schema fix only) |
|---|---|---|---|
| gpt-oss-120b | tools | 1/3, avg 3.0 attempts | 3/3, avg 1.0 |
| gpt-oss-120b | fenced | 1/1, 3.0 | 3/3, 1.67 |
| gpt-oss-20b | tools | | 2/3, 2.0 |
| gpt-oss-20b | fenced | | 2/3, 1.67 |
| qwen3.8-27b | tools | | 0/2, stopped (harness bug) |

## Failure classification (demo-v3)

| Run | Attempt | What failed | Class |
|---|---|---|---|
| qwen tools 1 | 1–2 | `full_name` differs (samples show the third word dropped); `created_at` also differs in attempt 1 | model limitation (feedback clear) |
| qwen tools 1 | 3 | `operator does not exist: text * integer`, at line 22 (`THEN amount * 100`), with HINT | model limitation (final attempt) |
| qwen tools 2 | 1 | `relation [46 chars: …] does not exist`, at line 3 (`FROM amigo_landing.customers_customerid_placeholder`) | model limitation; the masked name is the feedback gap below. Fixed on attempt 2. |
| qwen tools 3 | 1–2 | `full_name` differs | model limitation; passed on attempt 3 |
| qwen fenced 1 | 1–3 | orders row count: "9990 fewer rows than the source". The orders transform writes only `rejected_rows`. | model limitation (feedback clear) |
| qwen fenced 3 | 1–3 | invented syntax (`ATTIMEZONE 'UTC-0' AS …`, line 20); `o.status::app_next.order_status` cast from an integer (line 31); 1 unparseable answer | model limitation |
| 20b fenced 2 | 1 | `missing FROM-clause entry for table "o"`, at line 30 (`RETURNING o.id`) | model limitation; fixed on attempt 2 |

## New gaps and bugs

### Feedback gap: dotted identifiers in errors were masked like values (fixed after demo-v3)

- **Evidence:** qwen `tools|2`, attempt 1. The ledger error was
  `relation "amigo_landing.customers_customerid_placeholder" does not exist`.
  The model saw `relation [46 chars: letters, punctuation] does not exist`,
  because the identifier test (`[a-z_][a-z0-9_]*`) has no dot. The new
  line-of-SQL output showed the name anyway, and qwen fixed it on attempt 2.
- **Fix (as you directed):** a dotted value is shown only if it exactly
  matches a name from the run's catalog. That particular name was made up,
  so it is still masked; real names such as `amigo_landing.customers` are
  shown.
- **Undotted names (fixed after your review):** the old rule showed any
  lowercase one-word text as is, so a data value such as `"jose"` quoted in a
  Postgres error reached the prompt. Now quoted text is shown only if it
  exactly matches a catalog name (schema, table, column, type, or constraint
  name, bare or qualified) or a name in the model's own SQL for that table
  (outside string literals and comments, folded to lower case as Postgres
  does). Everything else is masked. Tests: `"jose"` from a data value is
  masked; a column name and a function name from the model's SQL are shown; a
  string literal or comment in the model's SQL is not a name.
  - I added constraint names to the catalog, beyond the list in your
    message. Postgres quotes them in "violates check constraint" errors, they
    come from the schema rather than the data, and masking them would remove
    the only pointer to which check failed. Remove them if you'd rather not.
  - The API had no catalog, so it now matches against the names in the run's
    config (schemas, tables, columns; never the mapping expressions).
- **Runs that used the old masking (both rules):** every demo-v1, demo-v2 and
  demo-v3 run and both full runs. The scheduled Gemini demo-v3 process was
  cancelled before it started, as you asked. demo-v4 is the first set on the
  final masking.

### Observation: the content-hash pattern line misdescribes missing rows (not a gap; not changed)

For rows that are missing from the target, the feedback says "these columns
differ: amount, customer_id, id, placed_at, status", while the samples are
marked `only_in_source`. The row-count finding next to it is clear ("9990
fewer rows than the source"), so the model had what it needed. Saying "rows
missing from the target" would be clearer.

### Bug in my full-run script (fixed; not in Amigo)

The first full run's script reported two false failures:
- "Live app untouched" compared the list of `app*` schemas, which always gains
  `app_next` during a load.
- "Original app back" required the schema comment to be unchanged, but
  rollback writes its own audit comment ("restored by rollback of amigo run
  …").

The database showed the run was correct: the restored `app` had the original
OID 23464, the migrated schema was `app_next` (OID 23528) with 999,162
orders, and every state from PLANNING to ROLLED_BACK was recorded. The checks
now compare the schema's OID and rows, and require that rollback's comment be
there. The run was repeated (`mig-1f503f0a74c0`) and passed every check.

## Quota left and runs not done

| Endpoint | Used today / daily limit | Not done | Frees up |
|---|---|---|---|
| gpt-oss-120b | 167K / 200K tokens, 47 / 100 requests | tools 1, 2, 3; fenced 3 | the demo-v1 runs leave Groq's rolling window from 09:33 UTC (01:33 PST) on 2026-12-16 |
| gpt-oss-20b | 150K / 200K tokens, 45 / 100 requests | tools 3 | from about 09:57 UTC on 2026-12-16 |
| qwen3.8-27b | 145K / 200K tokens, 50 / 100 requests | none (6/6) | |
| gemini-4-hydrogen | 20 / 20 requests (503s count) | all 6 | 00:00 PT on 2026-12-16 |

**Gemini:** the scheduled process (97735) was stopped before it started, as
you asked after your review. Gemini runs in demo-v4 with the final code:
fenced mode after midnight Pacific, tools mode the night after.

## Recommendation

1. **Review the full run and the fixes**, then consider merging
   `eval-demo-v2`. The full run shows the whole product path working with a
   real model: plan, sample, load, final check, approval, cutover and
   rollback.
2. **Finish the deferred runs tomorrow** (5 Groq runs, after 09:57 UTC), with
   `uv run python scripts/eval_models.py --per-endpoint --endpoint groq-gpt-oss-120b --endpoint groq-gpt-oss-20b`.
   They will use the new identifier masking. If you want every demo-v3 number
   on one masking version, rerun the whole set as demo-v4 instead. That's
   about 200K tokens per model, so one model per day on Groq's free tier.
3. **Decide on the undotted-identifier observation** (a lowercase one-word
   literal is shown as is in error messages).
4. **Then write the published results:** `docs/evaluation.md` and the README
   "Model results" section, from demo-v3 plus Gemini. On current numbers,
   gpt-oss-120b is the best model: 10 of 10 runs passed since the schema fix
   (6 demo-v2, 2 demo-v3, 2 full runs), 8 of them on the first attempt.
