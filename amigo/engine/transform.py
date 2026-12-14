"""Transform SQL: validate placeholders and bind them for psycopg.

A transform is one SQL statement per target table, written against
`amigo_landing.<table>` and writing into `app_next.<table>`. It must restrict
itself to one chunk with `:lo` and `:hi` on the driving table's key, and may
use `:run_id` (for quarantine rows).
"""

import re

PLACEHOLDER = re.compile(r"(?<![:\w]):(lo|hi|run_id)\b")  # not `::cast`, not `x:lo`
REQUIRED = {"lo", "hi"}


class TransformError(ValueError):
    pass


def placeholders(sql: str) -> set[str]:
    return set(PLACEHOLDER.findall(sql))


def validate(sql: str) -> str:
    """Reject a transform that can't be restricted to one chunk."""
    missing = REQUIRED - placeholders(sql)
    if missing:
        raise TransformError(f"transform is missing placeholder(s): {', '.join(sorted(':' + m for m in missing))}")
    return sql


def bind(sql: str) -> str:
    """`:lo` -> `%(lo)s` etc., escaping literal `%` so psycopg leaves it alone."""
    return PLACEHOLDER.sub(lambda m: f"%({m.group(1)})s", validate(sql).replace("%", "%%"))
