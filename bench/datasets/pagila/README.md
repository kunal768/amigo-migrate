# pagila

Pagila, a DVD-rental schema (PostgreSQL port of MySQL's Sakila), at tag `pagila-v3.1.0`
(commit `fef9675714cfba1756df4719b5e36075a7ddf90e`), from <https://github.com/devrimgunduz/pagila>.
v3.1.0 rather than 4.x: Pagila 4 needs PostgreSQL 18, and the compose databases run 17.

    bench/datasets/pagila/load.sh

downloads `pagila-schema.sql` and `pagila-data.sql` (3 MB) into `bench/.cache/pagila/`, checks their
SHA-256, loads them into the compose source as the schema `pagila`, plants the bad rows below, grants
`amigo_reader` SELECT on the schema, and creates the empty live target schema `pagila_app` on staging
and target from `bench/reference/pagila/ddl/`. It runs in about 5 seconds and can be rerun: it drops
and rebuilds everything it made. The upstream data is not committed.

License: `LICENSE` is the upstream `LICENSE.txt` at that tag (copyright Devrim Gündüz, MIT-style
permission text). The upstream README calls it the PostgreSQL License.

## Bad rows (bad_rows.sql)

Pagila is clean, so 17 changes give each rule in the reference contract a case to catch:

| What | Rows |
| --- | --- |
| Customers with a NULL email | 5, 50, 500 |
| Customers with no address (foreign key dropped, `address_id` NULL) | 10, 100, 200, 300 |
| Orphan payments: customers 9001–9003 don't exist | payments 32099–32104 |
| Rentals returned 2 days before they were rented | 2000, 4000, 8000, 12000 |

## Rows after load

| Table | Rows | | Table | Rows |
| --- | ---: | --- | --- | ---: |
| actor | 200 | | film_category | 1,000 |
| address | 603 | | inventory | 4,581 |
| category | 16 | | language | 6 |
| city | 600 | | payment | 16,055 |
| country | 109 | | rental | 16,044 |
| customer | 599 | | staff | 2 |
| film | 1,000 | | store | 2 |
| film_actor | 5,462 | | | |

The reference contract migrates six of them (countries, cities, addresses, customers, payments,
rentals) and has 37 checks: 5 foreign keys, row count, content hash and quarantine for each table,
and 14 invariants.
