# Model evaluation report: demo-v2

Date: 2026-12-15, finished 02:18 PST. Branch `eval-demo-v2` (local, not pushed).
Raw results: `eval/results/2026-12-15.jsonl` (git-ignored).

All runs are dry runs (sample in staging, no target writes) of the demo
migration, with `configs/demo_untagged.toml` (synthetic data) and the default
`masked` exposure policy. Free tiers only; no endpoint asked for billing and
nothing was charged.

## Summary

- The target-schema fix works. Before it, gpt-oss-120b passed 2 of 4 runs,
  each on its third attempt. After it, gpt-oss-120b passed 6 of 6: all three
  tools runs and one fenced run on the first attempt, the other two fenced
  runs on the second.
- gpt-oss-20b passed 4 of 6. Both failures repeated the same SQL error three
  times, and the feedback dropped the line and detail Postgres gave (a
  feedback gap, below).
- qwen3.8-27b was stopped after 2 runs (0 passed): a harness bug in the new
  rate-limit code threw away 3 of its 6 attempts. Its other mistakes were
  genuine model errors.
- Gemini 4 Hydrogen ran 0 runs. Its free tier allows 20 requests per day, and
  HTTP 503 ("high demand") responses count toward that. 503s during the smoke
  test and the first run used the whole day's quota without producing a
  token.
- Found: 3 harness bugs, 2 feedback gaps, 1 provider limit. None fixed. No
  check, invariant, task text or masking was changed.

## What was fixed

**The agent was shown the wrong target schema.** The prompt showed the live
schema `app` with the bare type `order_status` and
`REFERENCES app.customers`. Transforms write into `app_next`, where
`order_status` doesn't resolve (`app_next` is not on the search path) and
`app.order_status` is a different type. In demo-v1 every run lost one or two
attempts to it.

Fix (commit `1daa921`): the target schema is read from the catalog with an
empty search path, so every type and foreign-key target is schema-qualified,
and is shown as the run's shadow schema: `"schema": "app_next"`, status type
`app_next.order_status`, `REFERENCES app_next.customers(id)`. No change to the
task, checker, engine or masking.

New tests, `tests/test_schema.py` (5):

- The prompt's target schema names `app_next`, qualifies its types and
  foreign keys, and contains no `app.` name.
- Regression: for every table, an `INSERT INTO app_next.<table> (...) SELECT
  CAST(NULL AS <type as shown>) ... WHERE false` runs in staging after
  `app_next` is built exactly as the engine builds it. Postgres resolves every
  type and checks every assignment, and no row is written. Every enum label
  casts to the type as shown, and every foreign-key target resolves.
- The same check fails on the old prompt with `type "order_status" does not
  exist` (also verified against the pre-fix code).
- Two reads of the schemas give a byte-identical prompt prefix, and reading a
  schema restores the session's search path. The existing orchestrator test
  still checks that the prefix is identical across attempts.

Earlier on the same task (commit `7337d84`, on local `main`): rate-limit
retries, pacing and `tokens_per_minute` (`tests/test_ratelimit.py`, 25 tests).

**Test results:** full suite **222 passed** (9 min 31 s) before the
`eval-demo-v2` commit. After the Gemini pacing change, the tests that read
`configs/models.toml` were re-run: 40 passed. One existing test was updated:
`tests/test_api.py` pins the exact endpoint list from `models.toml`, so it now
lists the four new endpoints (still an exact match, and the key-leak
assertions are unchanged).

## Results

### demo-v2 (after the fix)

| Model | Provider | Mode | Passed | Avg attempts | Avg tokens/run | Main failure reasons |
|---|---|---|---|---|---|---|
| gpt-oss-120b | Groq | tools | 3/3 | 1.00 | 9,700 | none |
| gpt-oss-120b | Groq | fenced | 3/3 | 1.67 | 6,100 | first attempts: two statements for one table; a wrong table alias |
| gpt-oss-20b | Groq | tools | 2/3 | 2.00 | 24,000 | SQL error repeated 3 times (`RETURNING id` on `rejected_rows`); one attempt lost to harness bug 2 |
| gpt-oss-20b | Groq | fenced | 2/3 | 1.67 | 7,800 | SQL error repeated 3 times (`RETURNING src.id`) |
| qwen3.8-27b | Groq | tools | 0/2 (stopped) | 3.00 | 13,800 | 3 of 6 attempts lost to harness bug 1; times as UTC; wrong cents arithmetic |
| qwen3.8-27b | Groq | fenced | not run | | | stopped (harness bug 1) |
| gemini-4-hydrogen | Gemini | tools, fenced | not run | | | daily quota (20 requests) used up by 503s |

"Avg attempts" is over all counted runs, passed and failed (3 = used every
attempt). Other observations:

- **Wall time per run:** 34 s to 3 min. Most of it is pacing for Groq's
  8K-tokens-per-minute limit (gpt-oss-20b tools: 477 s of pacing over 3 runs).
- **Retries:** 10 in all, 106 s of waiting, all HTTP 429 with `Retry-After`.
  No retry was counted as a malformed call or a failed attempt.
- **Malformed calls:** gpt-oss models sometimes answered with text and no
  tool call (`no_tool_call`: 120b once, 20b twice), counted correctly.

### demo-v1 (before the fix, kept for comparison)

| Model | Mode | Passed | Avg attempts | Main failure reason |
|---|---|---|---|---|
| gpt-oss-120b | tools | 1/3 | 3.00 | `type "order_status" does not exist`, then `app.order_status`: the schema bug |
| gpt-oss-120b | fenced | 1/1 | 3.00 | same |

## Failure classification (demo-v2)

| Run | Attempt | What failed | Class |
|---|---|---|---|
| qwen tools 1 | 1 | `created_at` 5 h off: no `AT TIME ZONE`, plus a 1970 fallback for NULLs | model limitation (feedback showed source 07:30Z against target 02:30Z) |
| qwen tools 1 | 2 | not sent: OTPM 429 treated as "too large" | **harness bug 1** |
| qwen tools 1 | 3 | amounts 100× too large: removes the decimal point, then multiplies by 100 | model limitation (final attempt; no feedback follows) |
| qwen tools 2 | 1, 2 | not sent: OTPM 429 treated as "too large" | **harness bug 1** |
| qwen tools 2 | 3 | `invalid input syntax for type bigint: ""`: `split_part(trim(amount), '.', 1)::bigint` fails on `.5` | model limitation |
| 20b tools 1 | 1 | Groq HTTP 400 `tool_use_failed` (tool name `submit_transform<|channel|>commentary`) ended the attempt | **harness bug 2** (passed on attempt 2) |
| 20b tools 2 | 1–3 | `column "id" does not exist`, three times | **feedback gap 1**, with a model-limitation component |
| 20b fenced 2 | 1–3 | `missing FROM-clause entry for table "src"`, three times | **feedback gap 1**, with a model-limitation component |
| 120b fenced 2 | 1 | `cannot insert multiple commands into a prepared statement` | **feedback gap 2** (minor; passed on attempt 2) |
| 120b fenced 3 | 1 | `missing FROM-clause entry for table "o"` | model limitation (fixed on attempt 2) |

No spec gaps were found in demo-v2. Every rule the failed transforms broke is
stated in the task or the system prompt.

## Gaps and bugs found (not fixed)

### Harness bug 1: Groq's output-tokens-per-minute 429 is treated as a request that can never succeed

- **Evidence:** qwen3.8-27b, `tools|1` attempt 2 and `tools|2` attempts 1–2.
  Groq returned HTTP 429:
  `Request too large for model qwen/qwen3.8-27b ... on output tokens per minute (OTPM): Limit 1000, Requested 1606. The request's expected output tokens exceed the enforced limit; reduce max_tokens ...`
  `classify_error` matches "request too large" and raises
  `ModelRequestTooLarge`, so the attempt fails with `request_too_large` and
  nothing is retried. But the same endpoint with the same `max_tokens` (4096)
  succeeded on 6 of its 9 requests, so this is a per-minute limit that clears
  with time, not a request that can never succeed. The gpt-oss models don't
  have this OTPM limit.
- **Impact:** 3 of qwen's 6 attempts never reached the model. qwen was
  stopped after 2 runs so its other runs wouldn't measure this bug. Run
  `mig-1176fc3960f1` (`tools|3`) was interrupted in PLANNING. It is not
  recorded, and its row in `amigo.sqlite` stays in PLANNING.
- **Possible fix:** treat "request too large" as permanent only when the
  request's own size is over the limit (prompt tokens over the
  tokens-per-minute limit). Treat the OTPM form as rate limited, with a
  wait. Also consider setting qwen's `max_output_tokens` to fit the OTPM
  limit.

### Harness bug 2: provider-side tool-call validation errors end the attempt instead of counting as a malformed call

- **Evidence:** gpt-oss-20b `tools|1`, attempt 1. Groq returned HTTP 400
  `"code":"tool_use_failed"`, "attempted to call tool
  'submit_transform<|channel|>commentary' which was not in request.tools",
  with the model's output in `failed_generation`. The adapter raises
  `ModelError`, so the attempt fails as `model_error`.
- **Expected (PLAN.md):** a malformed call gets a clear error back as the tool
  result and counts against the attempt (limit 3), and the attempt continues.
  This is the same malformed call, caught by the provider instead of by
  Amigo.
- **Impact:** one attempt; the run passed on attempt 2.

### Harness bug 3: raw provider error text goes into the model's next prompt

- **Evidence:** the feedback for qwen `tools|1` attempt 3 begins
  "Attempt 2 did not produce a usable submission (request_too_large: HTTP 429:
  ... organization `<the account's Groq organization ID>` ... Upgrade to Dev
  Tier today at <Groq billing URL> ...)". `_retry_text` puts
  `failure: detail` for agent failures into the prompt verbatim.
- **Impact:** low. No database values are involved, and the text goes back to
  the provider that produced it. But the operator's organization ID and a
  billing upsell reach the model, and the text tells the model nothing it can
  act on. A provider error should get a fixed line (e.g. "the endpoint
  rejected the request"), with the detail kept in the event log.

### Feedback gap 1: SQL error feedback drops the line and detail Postgres gives

- **Evidence:** the engine ledger keeps the whole error, but
  `Exposure.sql_error` (`amigo/orchestrator/feedback.py`) keeps only the
  first line and drops `LINE n:` and `DETAIL:`.
  - gpt-oss-20b `tools|2`: the model was shown `column "id" does not exist`
    three times. Postgres had said
    `LINE 37: RETURNING id ^ DETAIL: There is a column named "id" in table "*SELECT*", but it cannot be referenced from this part of the query.`
    The transform has two `RETURNING id` clauses, and only the one on
    `amigo_meta.rejected_rows` is wrong.
  - gpt-oss-20b `fenced|2`: the model was shown
    `missing FROM-clause entry for table "src"` three times. Postgres had said
    `LINE 12: RETURNING src.id ^`.
- **Why it's a gap:** both models repeated the same mistake because the
  feedback didn't say where it was. The `LINE` context is the model's own SQL,
  not data. `DETAIL` can quote data, so dropping it by default is
  deliberate.
- **Your decision:** this is in the masking code. One option is to keep the
  `LINE n:` context (the model's own SQL) under every policy, and keep
  `DETAIL` only when it contains no quoted literal.

### Feedback gap 2 (minor): two statements for one table reach Postgres instead of being rejected at submission

- **Evidence:** gpt-oss-120b `fenced|2`, attempt 1. The orders transform was
  `WITH ... INSERT INTO app_next.orders ... RETURNING 1; INSERT INTO amigo_meta.rejected_rows ...`
  Feedback: `cannot insert multiple commands into a prepared statement`.
  "One statement per table" is in the system prompt. But
  `amigo/engine/transform.py:validate` only checks for the placeholders, so
  the model gets a driver error that doesn't name the rule.
- **Impact:** one attempt; it passed on attempt 2.
- **Possible fix:** reject a submission with more than one statement in
  `check_submission`, with the error "submit one statement per table (use a
  data-modifying CTE)". This is tool-call validation, not a checker change.

### Provider limit: Gemini 4 Hydrogen free tier is 20 requests per day, and 503s count

- **Evidence:** the 429 body says
  `generate_content_free_tier_requests, limit: 20, model: gemini-4-hydrogen, description: Generate content requests per day`.
  The day's requests were about 11 in the smoke test (all HTTP 503 "high
  demand") and 7 in demo-v2 `tools|1` (six 503s, then the 429). No tokens
  were produced.
- **Impact:** the eval stopped Gemini cleanly (`quota_exhausted`) and carried
  on with Groq, as designed. At 20 requests per day, Gemini's 6 runs (about
  20–40 requests with no 503s) need at least 2 days.
- **Also:** `DAILY_LIMITS` in `scripts/eval_models.py` has no entry for
  Gemini. It should be 20 requests, so the runner stops before the quota and
  503 retries can't use it up.

## Quota left and runs not done

Use over the last 24 hours (from the results files; Groq's window is rolling,
and Gemini's resets at midnight Pacific):

| Endpoint | Tokens used / daily limit | Requests used / daily limit | Runs not done |
|---|---|---|---|
| gpt-oss-120b | 147K / 200K | 38 / 100 | none (demo-v2 complete) |
| gpt-oss-20b | 95K / 200K | 19 / 100 | none (demo-v2 complete) |
| qwen3.8-27b | 28K / 200K (plus a few hundred in the interrupted run) | 6+ / 100 | tools 3; fenced 1, 2, 3 |
| gemini-4-hydrogen | 0 tokens | 20 / 20 | all 6 (resets 2026-12-16 00:00 PT) |

The full cutover run has not been done: it waits for your review.

## Recommendation

1. **Approve fixes for harness bugs 1–3 and feedback gap 2.** These are small
   changes to `amigo/models/` and the agent's tool validation, with tests,
   and touch no check, task or masking.
2. **Decide on feedback gap 1** (the `LINE`/`DETAIL` context in SQL error
   feedback). It is the most useful of the fixes: it caused both gpt-oss-20b
   failures.
3. **Then re-run as demo-v3.**
   - Run qwen's six runs after bug 1 is fixed; the bug makes its demo-v2 runs
     unusable.
   - Re-run gpt-oss-20b if feedback gap 1 is fixed.
   - gpt-oss-120b's demo-v2 results are already clean apart from one
     recovered attempt.
   - For Gemini, add the 20-request daily limit to the runner and run it
     right after the quota resets, fenced mode first (1 request per attempt).
     Or switch to a Gemini model with a larger free quota.
4. **Full cutover run:** gpt-oss-120b in tools mode is the clear choice
   (3 of 3 on the first attempt, about 10K tokens per run). It has room in
   its quota today (about 43K tokens left in the rolling window). I haven't
   run it: it waits for your review.
5. **Docs:** `docs/evaluation.md` and the README "Model results" section are
   not written yet. They should come after you've reviewed this, and ideally
   after demo-v3, so the published numbers don't include known harness bugs.
