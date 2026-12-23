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
- Set `SOURCE_MONGODB_URI` in the project's `.env`, or connect the source on the Setup page. Give Amigo
  a MongoDB user with the `read` role and nothing else: as with `amigo_reader` on Postgres, read-only
  access is the database's job.
- Amigo checks this with `connectionStatus` (`showPrivileges: true`) when you press Test and again
  when a run starts. It refuses a user whose roles or privileges allow `insert`, `update`, `remove`,
  `createCollection`, `dropCollection` or `dropDatabase` (and similar) on the source database, a
  `readWrite`, `dbOwner`, `dbAdmin` or `root` role, and a server without access control, where nothing
  proves the connection can't write.
- The compose `mongo` service runs with access control. `seed/mongo_roles.js` creates `amigo_reader`
  with the `read` role on `shop` and `pagila`; the seed scripts write as `amigo_admin`
  (`MONGODB_ADMIN_URI`). A volume made before this has no users; see below.
- The live and shadow schemas in Postgres need their own names (`live_schema`, `target_schema`), and the
  live schema has to exist with the target tables, as for any target.

## A compose MongoDB volume from before access control

Before 0.3, the compose `mongo` service ran without access control, and its volume has no users. With
the current `docker-compose.yml` the server starts with `--auth`, `seed/mongo_roles.js` doesn't run (it
only runs on an empty volume), and Amigo refuses the source: nobody can log in, and a connection that
isn't logged in can't prove it is read-only. Either add the two users and keep the documents, or start
fresh.

**Keep the documents.** While a server with access control has no users, MongoDB lets a connection from
inside the container create the first one. Use the passwords from your `.env` (`POSTGRES_PASSWORD` for
`amigo_admin`, `AMIGO_READER_PASSWORD` for `amigo_reader`; the defaults are shown):

    docker compose --profile mongo up -d mongo
    docker compose exec mongo mongosh admin --quiet --eval \
      'db.createUser({user: "amigo_admin", pwd: "amigo_admin", roles: ["root"]})'
    docker compose exec mongo mongosh "mongodb://amigo_admin:amigo_admin@localhost:27017/admin" --quiet --eval \
      'db.createUser({user: "amigo_reader", pwd: "amigo_reader",
                      roles: [{role: "read", db: "shop"}, {role: "read", db: "pagila"}]})'

**Start fresh.** This deletes the documents; `scripts/seed_mongo.py` makes the demo's again.

    docker compose --profile mongo rm -sf mongo
    docker volume rm amigo-migrate_amigo_mongo_data
    docker compose --profile mongo up -d mongo
    uv run python scripts/seed_mongo.py

Either way, set `SOURCE_MONGODB_URI` (or the Source card on the Setup page) to the reader,
`mongodb://amigo_reader:amigo_reader@localhost:27017/?authSource=admin`, and `MONGODB_ADMIN_URI` to the
admin for the seed script. The Test button on the Source card should then say "The user can only read".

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
