# chinook

Chinook, a digital music store, at tag `v1.4.5` (commit `4a944a942426e1f3263fe539155fb7ef92b04b4a`),
from <https://github.com/lerocha/chinook-database>.

    bench/datasets/chinook/load.sh

downloads `ChinookDatabase/DataSources/Chinook_PostgreSql.sql` (600 KB) into `bench/.cache/chinook/`,
checks its SHA-256, and loads it into the compose source as the schema `chinook`. The script creates
and connects to a database of its own (`DROP DATABASE`, `CREATE DATABASE`, `\c chinook`); `load.sh`
drops those three lines and runs the rest with `search_path = chinook`. Then it plants the bad rows
below, grants `amigo_reader` SELECT, and creates the empty live target schema `chinook_app` on staging
and target from `bench/reference/chinook/ddl/`. It runs in about 3 seconds and can be rerun. The
upstream data is not committed.

License: `LICENSE` is the upstream `LICENSE.md` at that tag (MIT, copyright Luis Rocha).

## Bad rows (bad_rows.sql)

| What | Rows |
| --- | --- |
| Customers with a NULL email (upstream `email` is NOT NULL; dropped) | 7, 23, 41 |
| Emails with capitals or spaces around them | customers 1, 3, 4, 33 |
| Tracks with no genre | 1, 2000 |
| Orphan invoices: customers 9001 and 9002 don't exist (foreign key dropped) | invoices 413–415 |
| Lines of those orphan invoices | invoice lines 2241–2247 |
| Lines whose invoice (9999) doesn't exist (foreign key dropped) | invoice lines 2248, 2249 |

## Rows after load

| Table | Rows | | Table | Rows |
| --- | ---: | --- | --- | ---: |
| album | 347 | | invoice_line | 2,249 |
| artist | 275 | | media_type | 5 |
| customer | 59 | | playlist | 18 |
| employee | 8 | | playlist_track | 8,715 |
| genre | 25 | | track | 3,503 |
| invoice | 415 | | | |

The reference contract migrates seven of them (genres, artists, albums, tracks, customers, invoices,
invoice lines) and has 38 checks: 5 foreign keys, row count, content hash and quarantine for each
table, and 12 invariants.
