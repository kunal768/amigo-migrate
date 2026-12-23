"""SQL text a person or a model wrote, read the way Postgres reads it, and run one statement at a time.

A file of SQL is split by pglast (Postgres's own parser, through libpg_query), never by hand: a hand-made
splitter and Postgres can disagree on where a string ends (an E'\\'' string, for one), and a statement
hidden in what the splitter took for a string would run unchecked. Each statement is then sent on its
own over the extended protocol, which refuses a string holding more than one statement, so what runs is
exactly what was parsed and checked.

Transaction control (BEGIN, COMMIT, ROLLBACK, SAVEPOINT, ...) is refused in any such file: a COMMIT would
end the transaction the caller relies on (the rolled-back scratch build, the shadow schema's build).

No I/O here: callers read the file and hold the connection.
"""

from __future__ import annotations

from dataclasses import dataclass

import pglast
import psycopg
from pglast import ast
from pglast.parser import ParseError


class SqlTextError(ValueError):
    """The text doesn't parse, or holds a statement no caller may run."""


@dataclass(frozen=True)
class Statement:
    text: str        # the statement as written (with any comment before it), without its semicolon
    node: ast.Node   # its parse tree


def statements(sql: str) -> list[Statement]:
    """The statements of `sql`, as Postgres would split them. Raises SqlTextError if it doesn't parse or
    holds transaction control."""
    try:
        raw = pglast.parse_sql(sql)
    except ParseError as exc:
        message = str(exc)
        if "unterminated quoted" in message or "unterminated dollar" in message:
            raise SqlTextError("a quote is not closed") from None
        if "unterminated /*" in message:
            raise SqlTextError("a comment is not closed") from None
        raise SqlTextError(f"it doesn't parse: {message}") from None
    data, out, start = sql.encode(), [], 0
    for r in raw:
        end = r.stmt_location + r.stmt_len if r.stmt_len else len(data)
        text = data[start:end].decode()
        start = end + 1  # past the semicolon
        if isinstance(r.stmt, ast.TransactionStmt):
            raise SqlTextError("transaction control (BEGIN, COMMIT, ROLLBACK, SAVEPOINT, ...) is not allowed")
        out.append(Statement(text, r.stmt))
    return out


def execute(conn: psycopg.Connection, statement: str) -> None:
    """Run one statement over the extended protocol: Postgres refuses a string with more than one, and
    no parameter placeholders are read (a % in the SQL stays as it is)."""
    conn.execute(statement, prepare=True)


def run_file_text(conn: psycopg.Connection, sql: str, after_each=None) -> None:
    """Run every statement of `sql`, one call each. `after_each(conn)` runs after each one (the caller's
    check that its transaction is still open, say)."""
    for s in statements(sql):
        execute(conn, s.text)
        if after_each:
            after_each(conn)
