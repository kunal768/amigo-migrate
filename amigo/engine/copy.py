"""Stream one key range of a source table into a landing table with COPY.

Bytes flow source -> Python -> destination in COPY's own blocks; no rows are
parsed or held in memory, whatever the size of the range.
"""

import psycopg
from psycopg import sql


def copy_range(
    src: psycopg.Connection, dst: psycopg.Connection, source_table: str, landing_table: str, key: str, lo: int, hi: int
) -> int:
    """COPY rows with lo <= key < hi. Returns the number of rows written."""
    select = sql.SQL("COPY (SELECT * FROM {} WHERE {} >= {} AND {} < {}) TO STDOUT (FORMAT BINARY)").format(
        sql.Identifier(*source_table.split(".")), sql.Identifier(key), sql.Literal(lo), sql.Identifier(key), sql.Literal(hi)
    )
    insert = sql.SQL("COPY {} FROM STDIN (FORMAT BINARY)").format(sql.Identifier(*landing_table.split(".")))
    with src.cursor() as out_cur, dst.cursor() as in_cur:
        with out_cur.copy(select) as out, in_cur.copy(insert) as inp:
            for block in out:
                inp.write(block)
        return in_cur.rowcount
