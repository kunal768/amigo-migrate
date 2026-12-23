# Drafting a contract

`amigo draft` asks a model to write the whole migration contract from a goal in plain English. A
person still reviews and approves the draft before any run uses it; independent code (the checker)
still proves the result.

```bash
amigo draft --goal "Move the pagila schema into app, one table per source table, emails lowercased" \
  --endpoint local-ollama
```

It profiles the source (see [Profiling the source](profile.md)), reads the source and target schemas,
sends them with the goal to the endpoint, and writes two files:

| File | What it holds | Who sees it |
| --- | --- | --- |
| `configs/<name>.draft.toml` | A checker config: tables, keys, columns with their mapping expressions, quarantine rules, invariants, sensitive tags. Every item has a one-line `why`. Open questions are at the top. | The checker and the reviewer. Never the transform model, like every file in `configs/`. |
| `tasks/<name>.draft.md` | The task description for the transform model. | The transform model, and the reviewer. |

`<name>` defaults to the source schema (or MongoDB database). An existing draft is never replaced
without `--force`.

The same is available as `POST /api/drafts` for operators and up. Both are audited (`drafted`, or
`draft_failed` with the errors and what the attempts cost).

## What the model sees

The drafting prompt holds the goal, the source schema, the target schema (or a note that there is
none), and the source profile, all built by `amigo/orchestrator/feedback.py`. It holds no raw value
from the source, except the min and max of number and date columns that are neither tagged nor
personal-looking, as the stripped profile allows:

- **Tagged columns** appear with name and type only, for every endpoint.
- **Personal-looking columns** (email, phone, name, address, birth date and the other patterns in
  `amigo/personal.py`) appear with name and type only when the endpoint is not marked `internal`.
- **Top values** go only to `internal` endpoints, and only when an admin turned them on.

Nothing under `bench/reference/` (the MigrationBench answer keys) is read by Amigo, and a test fails
if a mapping expression or invariant from one appears in a prompt.

## Validation and the one retry

The draft must parse as JSON and validate against the checker's config model. Amigo also checks that
every source table, key and target table it names exists. If it doesn't, the errors (field and
message, nothing else) go back to the model once, and it gets one more try. The retry does not echo
the failed draft. A draft that fails twice is refused, with its errors and its cost.

Fields the model does not choose are set by Amigo: the source connection, the target schema, the
target DDL files (from `--target-ddl` or the project config), and the quarantine table.

## Sensitive tags

The model proposes `sensitive = true` on columns. Amigo adds a tag to any column that reads a tagged
or personal-looking source column, so the drafted tags are a floor, not a suggestion. A drafted tag
counts as a tag from the moment the draft exists, in every later prompt. Only an approver can remove
one, and the removal is audited.

## Cost

Every call is priced at the endpoint's `prices` and counted against `--max-cost` (default $2.00) or,
through the API, `budgets.max_cost_usd` in the models file. The budget is checked before each call,
with the prompt and the endpoint's full `max_output_tokens` as the worst case. Tokens and cost are
printed, written in the draft's header and audited.

## What happens next

A draft is not used by any run. `amigo draft` prints where to review it; through the API, the draft
form opens the Review screen. A person reviews it there, a second person with the approver role
approves it, and runs then refuse any contract whose hash doesn't match the approval. See
[Reviewing and approving a contract](review.md).

If the target has no tables yet, the draft names `ddl/<name>/` as its target DDL, and that DDL is
drafted from the approved contract and approved separately: see [Drafting the target DDL](target-ddl.md).
