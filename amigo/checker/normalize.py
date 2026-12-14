"""Normalization: turn one column expression into a canonical SQL value.

Both sides of a comparison go through the same function, so two values that
mean the same thing hash the same:
  text       NULL and '' are the same (both become NULL)
  int        cast to bigint
  numeric    rounded to a fixed scale (12.5 and 12.50 match)
  timestamp  converted to UTC and printed to the microsecond
"""

from amigo.checker.config import Column, ColumnType

UTC_FORMAT = 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'


def normalize(expr: str, type_: ColumnType, scale: int = 2) -> str:
    if type_ == "text":
        return f"NULLIF(({expr})::text, '')"
    if type_ == "int":
        return f"(({expr})::bigint)"
    if type_ == "numeric":
        return f"round(({expr})::numeric, {int(scale)})"
    if type_ == "timestamp":
        # A timestamptz is an absolute instant; print it in UTC. Connections
        # run with TimeZone=UTC, so a bare `timestamp` is read as UTC too.
        return f"to_char(({expr})::timestamptz AT TIME ZONE 'UTC', '{UTC_FORMAT}')"
    raise ValueError(f"unknown column type: {type_}")


def row_json(columns: list[Column], side: str) -> str:
    """One row as a JSON array of normalized values. JSON keeps NULL distinct
    from the string 'null' and escapes any separator inside a value."""
    values = [normalize(getattr(c, side), c.type, c.scale) for c in columns]
    return f"json_build_array({', '.join(values)})::text"


def ordered_hash(value: str, order_by: str, where: str = "true") -> str:
    """SHA-256 over values concatenated in key order. NULL for an empty set."""
    return (
        f"encode(sha256(convert_to("
        f"string_agg({value}, E'\\n' ORDER BY {order_by}) FILTER (WHERE {where})"
        f", 'UTF8')), 'hex')"
    )
