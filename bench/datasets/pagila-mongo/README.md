# pagila-mongo

A MongoDB collection built from Pagila: `pagila.customers`, one document per customer, with the
address nested as an object and the customer's payments embedded as an array.

    bench/datasets/pagila-mongo/load.sh

loads Pagila first (`../pagila/load.sh`, with its bad rows), starts the compose MongoDB (profile
`mongo`) if it isn't running, builds the collection with `build.py`, and creates the empty live target
schema `pagila_mongo_app` on staging and target from `bench/reference/pagila-mongo/ddl/`. `build.py`
reads Pagila with `SOURCE_DSN` (read-only) and writes with `MONGODB_ADMIN_URI` (default: the compose
admin user). It streams both queries and inserts in batches of 100. The whole load runs in about
5 seconds. `amigo_reader` can read the database `pagila` already (`seed/mongo_roles.js`).

Running the reference check needs `SOURCE_MONGODB_URI` (`.env.example` has the compose value).

License: derived from Pagila, so `LICENSE` is Pagila's (see `../pagila/README.md`).

## What's messy in the documents

Besides Pagila's bad rows (3 customers without an email, 4 without an address; the 6 orphan payments
have no customer document, so they are left out):

| What | Documents |
| --- | --- |
| No `email` field | 5, 50, 500 |
| No `address` field | 10, 100, 200, 300 |
| Every payment `amount` is a string (`"4.99"`); the first one has spaces (`" 3.99 "`) | 7, 70 |
| `payments` is an empty array | 13, 130 |

Names are in capitals as in Pagila, emails lowercased, dates are BSON dates.

## Size

599 documents with 15,998 embedded payments. The reference contract has 2 tables (customers, and
payments fanned out from the array) and 16 checks: 1 foreign key, row count and content hash for
each table, a quarantine check for each, and 9 invariants with fixed expected values (document
tables can't compare with a source query yet, docs/mongodb.md).
