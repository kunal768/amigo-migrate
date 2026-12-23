# Discarded runs

These result files are kept for the record and left out of every result. Each one was set aside because
of a fault in the bench, not in the model. The pivot log (`docs/findings/pivot-log.md`, milestone 7) has
the details.

| File | Runs | Cost | Why it was set aside |
| --- | --- | --- | --- |
| `pagila-mongo/e2e/claude-sonnet-5-6-20261223-010556.json` | 3 | $0.4391 | The drafter's prompt didn't describe MongoDB contracts (`target_key`, `rows`, document paths, `expected`-only invariants), so every draft was invalid. Fixed by `DRAFT_MONGODB`. |
| `pagila-mongo/e2e/claude-sonnet-5-6-20261223-011322.json` | 3 | $0.5122 | The first version of those MongoDB rules told the model to set `expected_ratio`, which made the row count check expect 26.7 times the rows. Fixed in the prompt. |
| `chinook/e2e/local-ollama-20261223-015236.json` | 3 | $0 | The drafter refused the prompt before any call (it doesn't fit the 16K context), but the runner recorded `draft_invalid` with no reason. The runner now records `draft_too_large` and the reason; the pair was rerun. |
| `pagila/e2e/local-ollama-20261223-021144.json` | 3 | $0 | Same as the Chinook file above. |
