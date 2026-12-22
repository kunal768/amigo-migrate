# demo-planted

The synthetic dataset Amigo's demo and tests use: `legacy.customers` and `legacy.orders`, generated
by `seed/source/02_seed.sql`. docker-compose.yml seeds it into the source when the volume is
created, at `AMIGO_SEED_SCALE` (1 by default: about 100,000 customers and 1,000,000 orders).

    AMIGO_SEED_SCALE=0.1 bench/datasets/demo-planted/load.sh

reloads it from scratch without recreating the volume: it drops the schema `legacy`, reruns the two
seed files at that scale, grants `amigo_reader` SELECT, and recreates the empty live schema `app`
on staging and target from `bench/datasets/demo-planted/ddl/`. Nothing is downloaded and there is no
`fetch.sh`: the generator is in the repo and deterministic (same scale, same rows). At scale 0.1 it
runs in about 2 seconds: 9,896 customers and 100,032 orders.

License: Amigo's own (Apache 2.0, `LICENSE` at the repo root).

## Bad rows

They are generated, not planted afterwards, so there is no `bad_rows.sql`; the comment at the top of
`seed/source/02_seed.sql` lists them: gaps in both id sequences, NULL and empty-string emails and
phones, one- and three-word and unicode names, amounts as text in odd formats (`'12.5'`,
`' 7.00 '`, `'.5'`), local timestamps inside the 2024 and 2025 New York DST changes, about 0.1%
orphan orders, and a block of hard cases at the start, middle and end of each id range.

The seven planted transform bugs in `tests/planted_bugs/` (a dropped NULL email, a truncated name,
New York times read as UTC, amounts rounded to dollars, orphans loaded, orphans dropped silently, a
chunk-boundary off-by-one) are each caught by this contract; `tests/test_planted_bugs.py` checks it.

The reference contract (`config.toml`, `transforms/`) and this folder's `task.md` and `ddl/` are copies of `configs/demo.toml`, `tasks/demo.md`, the seed's target DDL and
the correct transforms; `tests/test_bench_reference.py` fails if a copy drifts. 14 checks: 1 foreign
key, row count, content hash and quarantine for each table, and 7 invariants.
