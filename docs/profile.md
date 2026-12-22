# Profiling the source

`amigo profile` measures what the source holds, without a model: the starting point for writing (or,
later, drafting) a migration contract.

    uv run amigo profile                    # the source of the project's checker config
    uv run amigo profile --schema pagila    # a Postgres schema (repeat --schema for several)
    uv run amigo profile --mongodb pagila   # a MongoDB database

It reads only through the read-only source login (`SOURCE_DSN` as `amigo_reader`, or
`SOURCE_MONGODB_URI`), never landing tables, and saves the JSON profile in the project's `profiles/`
folder as `<kind>-<schemas or database>.json` (`profiles/` is git-ignored). Every profile is audited.
The API twin is `POST /api/profile` (operator) and `GET /api/profile` (anyone signed in).

On full-size Pagila (15 tables, 16,055 payments) it takes about half a second.

## What's in a profile

Per table (or collection):

- **Row count**, exact below 10 million rows (the planner's estimate above, marked
  `row_count_estimated`).
- **Per column:** NULL count and rate, distinct count, min and max for numbers and dates, and for text
  the length range and how many values are empty (`''`), padded with spaces, number-like, or not
  lowercase. A table above 200,000 rows is profiled from a repeatable sample of about 100,000
  (`sampled: true`, `sample_rows`); its counts are from the sample and its distinct counts are
  estimates.
- **Keys:** the primary key and unique constraints from the catalog, and key candidates: integer,
  uuid or key-named text columns with no NULL and no repeat.
- **Foreign keys** declared in the catalog, each with its orphan count.
- **MongoDB:** every field path (`address.city`, `payments[].amount` for array elements) with how often
  each BSON type appears, how often the field is missing, and the same counts as above. `chunkable`
  says whether every `_id` is an integer.

Across tables:

- **Likely foreign keys:** a column whose name names another table and that table's key
  (`customer_id` to `customer.customer_id` or `customers.id`), when at least 90% of its distinct values
  are found there. Each has its orphan count: rows that point at no parent, which a contract must
  quarantine or fix.
- **Suggested invariants:** row counts that must match, sums of money-like columns, counts per value of
  status-like columns, and the foreign keys above. Postgres suggestions carry a source query; MongoDB
  ones a fixed expected number.

## No raw values

A profile holds no value of a text column, and no value of any column beyond the min and max of numbers
and dates. `tests/test_profile.py` looks for every source text value in the default profile of the demo
and of Pagila, and fails if one appears.

With the admin setting `profile-top-values` on, low-cardinality columns (20 values or fewer) also list
their ten most common values, never for tagged columns or for columns whose names look personal (email,
phone, name, address and the like). The profile then says `raw_values: true`, and it reaches only model
endpoints marked `internal`: for any other, the top values are removed first
(`amigo/orchestrator/feedback.py`).

    uv run amigo admin settings --profile-top-values on
