"""Schema setup in a destination database (staging or target).

amigo_landing  UNLOGGED copies of source tables, one chunk at a time
amigo_meta     run bookkeeping: the chunk ledger (M2) and quarantined rows
app_next       the shadow schema the transform writes into
"""

from collections.abc import Callable
from pathlib import Path

import psycopg
from psycopg import sql

from amigo import sqltext

READER = "amigo_reader"
SCRATCH = "amigo_ddl_scratch"  # fixed, so names read from it are the same on every call


class DDLError(RuntimeError):
    """A DDL file failed to run (the database's message, first line: names, never row data)."""


class ScratchEnded(DDLError):
    """A statement ended the scratch build's transaction."""


def recreate_shadow_schema(conn: psycopg.Connection, schema_file: Path, schema: str = "app_next") -> None:
    """Drop and rebuild the shadow schema: tables, primary keys and enum only.

    No foreign keys and no secondary indexes: those are added after the load,
    during FINAL_CHECK.
    """
    ident = sql.Identifier(schema)
    conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(ident, sql.Identifier(READER)))
    _run_file_in_schema(conn, schema_file, schema)


def apply_file_in_schema(conn: psycopg.Connection, path: Path, schema: str) -> None:
    """Run an unqualified DDL file (indexes, constraints) inside `schema`."""
    _run_file_in_schema(conn, path, schema)


def in_scratch_schema[T](files: dict[str, Path], use: Callable[[psycopg.Connection, str], T],
                         db: str = "staging") -> T:
    """Build the target DDL (schema, indexes and constraints files) in a scratch schema on `db`, with its
    write login, and return use(conn, schema). The transaction is always rolled back: nothing is kept.

    For checking a drafted DDL before a person approves it, and for describing the target a run will
    build when the target has no live schema yet. `use` gets a connection inside that transaction and
    must only read."""
    from amigo.engine.connections import connect_writer

    with connect_writer(db) as conn:
        try:
            conn.execute("SET LOCAL statement_timeout = '20s'")
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(SCRATCH)))
            _still_in_transaction(conn)
            for key in ("schema_file", "indexes_file", "constraints_file"):
                try:
                    _run_file_in_schema(conn, files[key], SCRATCH, after_each=_still_in_transaction)
                except psycopg.Error as exc:
                    first = (str(exc).strip().splitlines() or ["error"])[0]
                    raise DDLError(f"{Path(files[key]).name}: {first}") from None
            _still_in_transaction(conn)
            return use(conn, SCRATCH)
        except ScratchEnded:
            # Something committed part of the build (the parser refuses transaction control, so this is the
            # second line of defence): take the scratch schema away and stop.
            conn.rollback()
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(SCRATCH)))
            conn.commit()
            raise
        finally:
            conn.rollback()


def ensure_meta(conn: psycopg.Connection) -> None:
    conn.execute("CREATE SCHEMA IF NOT EXISTS amigo_meta")
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA amigo_meta TO {}").format(sql.Identifier(READER)))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS amigo_meta.rejected_rows (
            run_id      text        NOT NULL,
            table_name  text        NOT NULL,
            source_key  text        NOT NULL,
            reason      text        NOT NULL,
            rejected_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (run_id, table_name, source_key)
        )
        """
    )


def create_landing_table(dst: psycopg.Connection, src: psycopg.Connection, source_table: str) -> str:
    """(Re)create amigo_landing.<name> with the source table's exact column types."""
    _, name = source_table.split(".")
    columns = src.execute(
        """
        SELECT a.attname, format_type(a.atttypid, a.atttypmod)
        FROM pg_attribute a
        WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY a.attnum
        """,
        (source_table,),
    ).fetchall()
    if not columns:
        raise ValueError(f"source table {source_table} not found")
    landing = sql.Identifier("amigo_landing", name)
    column_defs = sql.SQL(", ").join(
        sql.SQL("{} {}").format(sql.Identifier(col), sql.SQL(type_)) for col, type_ in columns
    )
    dst.execute("CREATE SCHEMA IF NOT EXISTS amigo_landing")
    dst.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(landing))
    dst.execute(sql.SQL("CREATE UNLOGGED TABLE {} ({})").format(landing, column_defs))
    return f"amigo_landing.{name}"


def _run_file_in_schema(conn: psycopg.Connection, path: Path, schema: str, after_each=None) -> None:
    """Run a DDL file's statements inside `schema`, as Postgres parses them, one call each over the
    extended protocol (amigo/sqltext.py): never the file's text as one query, which would run a statement
    a checker didn't see, and never transaction control."""
    try:
        parsed = sqltext.statements(Path(path).read_text())
    except sqltext.SqlTextError as exc:
        raise DDLError(f"{Path(path).name}: {exc}") from None
    conn.execute(sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(schema)))
    for statement in parsed:
        sqltext.execute(conn, statement.text)
        if after_each:
            after_each(conn)
    conn.execute("SET LOCAL search_path = DEFAULT")


def _still_in_transaction(conn: psycopg.Connection) -> None:
    """The scratch build is one transaction, rolled back at the end: if a statement ended it, stop."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise ScratchEnded("a statement ended the scratch build's transaction; nothing more is run")
