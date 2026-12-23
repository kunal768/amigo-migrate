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
  status-like columns, and the foreign keys above. Money sums and per-value counts on Postgres carry a
  source query, and MongoDB row counts a fixed expected number.

## No text values, and what a model sees

A default profile holds no value of a text column. It does hold real values of other columns: the min
and max of every number and date column, which are values from the source. A column the contract tags
sensitive is the exception: the profiler computes nothing from its values (no min, max, counts, lengths
or shapes), so it holds only its name and type, in the saved file and in every API response. A profile
saved before a column was tagged is cut the same way when the API returns it. `tests/test_profile.py`
looks for every source text value in the default profile of the demo and of Pagila, and fails if one
appears.

With the admin setting `profile-top-values` on, low-cardinality columns (20 values or fewer) also list
their ten most common values, never for tagged columns or for columns whose names look personal (email,
phone, name, address, birth date and the like; the one list is `amigo/personal.py`). The profile then
says `raw_values: true`.

A profile reaches a model only through `amigo/orchestrator/feedback.py`, which strips it first:

- **Tagged columns**, for every endpoint, keep their name and type only: no NULL rate, min, max,
  distinct count, length or shape stats, and no top values. Foreign keys and suggested invariants on
  them are dropped.
- **Personal-looking columns** are stripped the same way for any endpoint not marked `internal`.
- **Top values** go to `internal` endpoints only.
- **Other columns keep their stats**, including the min and max of numbers and dates.

    uv run amigo admin settings --profile-top-values on
