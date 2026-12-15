"""Sizes of the seeded source, read from the database, so tests hold at any seed
scale (AMIGO_SEED_SCALE: 1 locally, 0.1 in CI). At scale 1 every value here
equals the constant the tests used before."""

import math
import os

import psycopg

from amigo import settings

SCALE = float(os.environ.get("AMIGO_SEED_SCALE", "1"))
CHUNK_ROWS = 10_000  # configs/demo.toml


def _q(sql: str) -> int:
    with psycopg.connect(settings.source_dsn()) as conn:
        return conn.execute(sql).fetchone()[0]


def rows(table: str) -> int:
    return _q(f"SELECT count(*) FROM legacy.{table}")


def chunks(table: str, chunk_rows: int = CHUNK_ROWS) -> int:
    return math.ceil(rows(table) / chunk_rows)


def orphans() -> int:
    return _q("SELECT count(*) FROM legacy.orders o WHERE NOT EXISTS "
              "(SELECT 1 FROM legacy.customers c WHERE c.id = o.customer_id)")


def loadable_orders() -> int:
    return rows("orders") - orphans()
