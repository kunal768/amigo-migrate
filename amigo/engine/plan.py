"""Chunk planning: split a source table's key space into ranges of ~N rows.

Boundaries are real keys: a chunk is [lo, hi) where lo is the first key in the
chunk and hi is the first key of the next chunk (max key + 1 for the last).
Computed once per run and stored, so every worker and every resume agrees.
"""

from dataclasses import dataclass
from itertools import pairwise

import psycopg
from psycopg import sql


@dataclass(frozen=True)
class Chunk:
    table: str  # target table name
    seq: int  # 0-based position within the table
    lo: int  # inclusive
    hi: int  # exclusive


def plan_chunks(src: psycopg.Connection, table: str, source_table: str, key: str, chunk_rows: int) -> list[Chunk]:
    query = sql.SQL(
        """
        SELECT key FROM (
            SELECT {key} AS key, row_number() OVER (ORDER BY {key}) AS rn FROM {source}
        ) AS numbered
        WHERE (rn - 1) % {n} = 0
        UNION ALL
        SELECT max({key}) + 1 FROM {source}
        ORDER BY 1
        """
    ).format(key=sql.Identifier(key), source=sql.Identifier(*source_table.split(".")), n=sql.Literal(chunk_rows))
    bounds = [row[0] for row in src.execute(query) if row[0] is not None]
    return [Chunk(table, i, lo, hi) for i, (lo, hi) in enumerate(pairwise(bounds))]
