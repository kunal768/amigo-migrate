# MongoDB sources

Amigo can migrate a MongoDB collection into Postgres. One collection can fan out into several target
tables, for example orders and their line items, and each table is checked against the documents
themselves, chunk by chunk, with no model involved.

The demo: `configs/shop_mongo.toml`, `tasks/shop_mongo.md` and the documents from
`scripts/seed_mongo.py` (nested arrays, missing fields and mixed types on purpose).

    docker compose --profile mongo up -d mongo
    uv run python scripts/seed_mongo.py
    uv run amigo run --config configs/shop_mongo.toml --task tasks/shop_mongo.md --dry-run

## Setup

- Install the extra: `pip install "amigo-migrate[mongodb]"` (the container image includes it).
- Set `SOURCE_MONGODB_URI` in the project's `.env`. Give Amigo a MongoDB user with the `read` role and
  nothing else: as with `amigo_reader` on Postgres, read-only access is the database's job.
- The live and shadow schemas in Postgres need their own names (`live_schema`, `target_schema`), and the
  live schema has to exist with the target tables, as for any target.

## The connector interface

Everything the engine and the checker need from a source is behind one interface
(`amigo/connectors/`): plan chunks by key, check whether a range has rows, create and fill the landing
table, stream a range as rows (for Python transforms) and describe the source to the agent. Postgres
sources go through the same interface; their behavior hasn't changed.

## How documents reach a transform

- **Chunks** are ranges of `_id`, which must be an integer. Boundaries are real ids, as for Postgres.
- **SQL transforms** read `amigo_landing.<collection>`, one row per document: `_id bigint` and
  `doc jsonb`. BSON types become JSON: dates are ISO 8601 strings in UTC, decimals and object ids are
  strings, binary data is hex. `jsonb_array_elements(doc -> 'items') WITH ORDINALITY` fans an array out.
- **Python transforms** ([python-transforms.md](python-transforms.md)) get each document as a dict.
- **The agent** sees the landing table and, for each collection, the fields found in a sample of 200
  documents with how often each type appears (`"total": {"double": 120, "string": 80}`). Names and counts
  only, never values.

## How the checker reads documents

A MongoDB table in the checker config names document paths instead of SQL:

```toml
[source]
kind = "mongodb"
database = "shop"

[[tables]]
name = "order_items"
source_table = "orders"     # the collection
key = "_id"
rows = "items"              # one target row per element of items
target_key = "order_id"     # the target column that holds the document's _id

  [[tables.columns]]
  name = "line"
  type = "int"
  source = "items.#"        # the element's position, from 0
  target = "t.line"

  [[tables.columns]]
  name = "price"
  type = "numeric"
  source = "items.price"    # a path inside the element
  target = "t.price_cents / 100.0"
```

- A `source` is a dotted path from the document root (`customer.email`). With `rows`, a path that starts
  with that field reads the current element, and `<rows>.#` is its index.
- The checker reads the documents from MongoDB, never from the landing table, and reduces each value to the
  same canonical text the target's normalized SQL prints: NULL and `""` are the same for text, numbers and
  digit strings both count as `int`, `numeric` is rounded half away from zero to the column's scale, and a
  timestamp is a date or an ISO 8601 string (UTC when it has no zone).
- Per chunk it compares row counts and a hash of the rows, grouped by document and compared as multisets,
  so a fanned-out table needs no row order. A failing chunk keeps up to five documents whose rows differ,
  with one differing row from each side. The final check adds whole-table counts and the invariants.

## Limits, for now

- `_id` must be an integer. Collections keyed on ObjectId can't be chunked yet.
- No quarantine rules for document tables, no `sample = "referenced"`, and invariants can only compare
  the target with a fixed value (`expected`), not with a source query.
- Verify mode (`amigo verify`) reads Postgres sources only.
