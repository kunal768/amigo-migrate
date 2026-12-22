"""Stream one key range of a source table into a landing table with COPY.

Bytes flow source -> Python -> destination in COPY's own blocks; no rows are
parsed or held in memory, whatever the size of the range.
"""

import psycopg
from psycopg import sql

from amigo.engine.faults import pause_in_copy


def copy_range(
    src: psycopg.Connection, dst: psycopg.Connection, source_table: str, landing_table: str, key: str, lo: int, hi: int,
    where: str | None = None,
) -> int:
    """COPY rows with lo <= key < hi (and `where`, a condition over the alias `s`, when given).
    Returns the number of rows written."""
    select = sql.SQL("COPY (SELECT s.* FROM {} AS s WHERE s.{} >= {} AND s.{} < {}{}) TO STDOUT (FORMAT BINARY)").format(
        sql.Identifier(*source_table.split(".")), sql.Identifier(key), sql.Literal(lo), sql.Identifier(key),
        sql.Literal(hi), sql.SQL(f" AND ({where})") if where else sql.SQL(""),
    )
    insert = sql.SQL("COPY {} FROM STDIN (FORMAT BINARY)").format(sql.Identifier(*landing_table.split(".")))
    with src.cursor() as out_cur, dst.cursor() as in_cur:
        with out_cur.copy(select) as out, in_cur.copy(insert) as inp:
            for i, block in enumerate(out):
                inp.write(block)
                if i == 0:
                    pause_in_copy()  # no-op unless AMIGO_FAULT is set (tests)
        return in_cur.rowcount
