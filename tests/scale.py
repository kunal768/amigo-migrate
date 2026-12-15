"""Expected sizes for tests, read from the real source database (never from
app_next, the target or the engine ledger), so tests hold at any seed scale
(AMIGO_SEED_SCALE: 1 locally, 0.1 in CI). At scale 1 every value here equals
the constant the tests used before.

Where each value comes from:
- SCALE: the scale the seed recorded on the source database (seed/source/02_seed.sql).
- rows(t): count(*) of legacy.<t> in the source.
- orphans(): an anti-join over legacy.orders and legacy.customers in the source.
- chunks(t): ceil(rows(t) / chunk_rows); the engine cuts a chunk at every
  chunk_rows-th source key, and chunk_rows is 10,000 in configs/demo.toml.
- sample_seqs(t): the chunks a sample run loads, {0, n // 2, n - 1} of chunks(t).
"""

import math
import re

import psycopg

from amigo import settings

CHUNK_ROWS = 10_000  # configs/demo.toml


def _q(sql: str):
    with psycopg.connect(settings.source_dsn()) as conn:
        return conn.execute(sql).fetchone()[0]


def _seed_scale() -> float:
    comment = _q("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = current_database()")
    m = re.fullmatch(r"amigo seed scale=([0-9.]+)", comment or "")
    if not m:
        raise RuntimeError("the source has no recorded seed scale; rebuild it (make demo-reset, then "
                           "docker compose up -d --wait)")
    return float(m.group(1))


SCALE = _seed_scale()


def rows(table: str) -> int:
    return _q(f"SELECT count(*) FROM legacy.{table}")


def chunks(table: str, chunk_rows: int = CHUNK_ROWS) -> int:
    return math.ceil(rows(table) / chunk_rows)


def orphans() -> int:
    return _q("SELECT count(*) FROM legacy.orders o WHERE NOT EXISTS "
              "(SELECT 1 FROM legacy.customers c WHERE c.id = o.customer_id)")


def loadable_orders() -> int:
    return rows("orders") - orphans()


def sample_seqs(table: str) -> list[int]:
    n = chunks(table)
    return sorted({0, n // 2, n - 1})
