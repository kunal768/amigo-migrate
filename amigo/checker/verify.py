"""Verify mode: run the checker against a migration that another tool loaded.

No agent and no engine: Amigo reads the source and the target, chunks the
source on its key, and produces the same report the full pipeline does.

Both connections must belong to roles that can only read. That is checked
against the database's own privileges before anything else runs, and the run
is refused otherwise: a session's read_only flag can be turned off, grants can't.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

import psycopg

from amigo.checker.checks import plan_ranges
from amigo.checker.config import Config
from amigo.checker.report import KeyRange, Report
from amigo.checker.run import ChunkCallback, connect_readonly, run_checks

QUALIFIED_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$")
SCHEMA_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
MAX_LISTED = 5

# Nothing is quarantined: every row the config says must be set aside counts as missing.
NO_QUARANTINE = "(SELECT NULL::text AS run_id, NULL::text AS table_name, NULL::text AS source_key WHERE false)"

# Writable relations and schemas the role can reach, outside the system catalogs.
_WRITABLE_TABLES = """
    SELECT n.nspname || '.' || c.relname
    FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_(toast|temp)'
      AND has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
    ORDER BY 1 LIMIT %(limit)s
"""
_WRITABLE_SCHEMAS = """
    SELECT n.nspname FROM pg_namespace AS n
    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_(toast|temp)'
      AND has_schema_privilege(n.oid, 'CREATE')
    ORDER BY 1 LIMIT %(limit)s
"""


class VerifyRefused(Exception):
    """Verify mode won't run: a role can write, or the target isn't what the config describes."""


@dataclass(frozen=True)
class Quarantine:
    """Where the other tool put the rows it set aside. `table` has columns table_name and source_key,
    and run_id too when `run_id` is given. None: the tool sets nothing aside."""

    table: str | None = None
    run_id: str | None = None

    def relation(self) -> str:
        if self.table is None:
            return NO_QUARANTINE
        if self.run_id is not None:
            return self.table  # the checker's queries filter on r.run_id = %(run_id)s
        return (f"(SELECT %(run_id)s::text AS run_id, q.table_name::text AS table_name, "
                f"q.source_key::text AS source_key FROM {self.table} AS q)")


def assert_select_only(conn: psycopg.Connection, side: str) -> None:
    """Refuse a role that could change anything: a superuser, or one that can write to any table
    or create in any schema it can reach."""
    user, superuser = conn.execute(
        "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
    if superuser:
        raise VerifyRefused(f"{side}: role {user} is a superuser. Connect as a role with SELECT-only grants.")
    limit = {"limit": MAX_LISTED}
    tables = [r[0] for r in conn.execute(_WRITABLE_TABLES, limit)]
    schemas = [r[0] for r in conn.execute(_WRITABLE_SCHEMAS, limit)]
    if tables or schemas:
        found = ([f"write access to {', '.join(tables)}"] if tables else []) + \
                ([f"CREATE on schema {', '.join(schemas)}"] if schemas else [])
        raise VerifyRefused(f"{side}: role {user} is not read-only ({'; '.join(found)}). "
                            "Connect as a role with SELECT-only grants.")


def _check_target(tgt: psycopg.Connection, cfg: Config, schema: str, quarantine: Quarantine) -> None:
    """Fail early, with a plain message, when the target doesn't have what the config names."""
    if not SCHEMA_NAME.match(schema):
        raise VerifyRefused(f"invalid schema name {schema!r}")
    missing = [f"{schema}.{t.name}" for t in cfg.tables
               if tgt.execute("SELECT to_regclass(%s) IS NULL", (f"{schema}.{t.name}",)).fetchone()[0]]
    if missing:
        raise VerifyRefused(f"target: no table {', '.join(missing)}")
    if quarantine.table is None:
        return
    if not QUALIFIED_NAME.match(quarantine.table):
        raise VerifyRefused(f"quarantine table must be schema.table, got {quarantine.table!r}")
    columns = "table_name, source_key" + (", run_id" if quarantine.run_id is not None else "")
    try:
        tgt.execute(f"SELECT {columns} FROM {quarantine.table} LIMIT 0")
    except psycopg.Error as exc:
        tgt.rollback()
        raise VerifyRefused(f"target: can't read {columns} from {quarantine.table}: "
                            f"{str(exc).strip().splitlines()[0]}") from None


def verify(cfg: Config, source_dsn: str, target_dsn: str, schema: str,
           quarantine: Quarantine | None = None, report_id: str = "verify",
           on_plan: Callable[[dict[str, list[KeyRange]]], None] | None = None,
           on_chunk: ChunkCallback | None = None) -> Report:
    """Check `schema` in the target against the source, on read-only connections only.

    `on_plan` gets each table's chunk ranges before checking starts, and `on_chunk` each chunk's
    outcome as it is checked; both are for showing progress."""
    quarantine = quarantine or Quarantine()
    if cfg.source.kind != "postgres":
        raise VerifyRefused(f"verify mode reads Postgres sources only, for now; this config's source is {cfg.source.kind}")
    with connect_readonly(source_dsn) as src, connect_readonly(target_dsn) as tgt:
        assert_select_only(src, "source")
        assert_select_only(tgt, "target")
        _check_target(tgt, cfg, schema, quarantine)
        checked = cfg.model_copy(update={"quarantine_table": quarantine.relation()})
        run_id = quarantine.run_id if quarantine.run_id is not None else report_id
        ranges = {t.name: plan_ranges(src, t) for t in cfg.tables}
        if on_plan:
            on_plan(ranges)
        return run_checks(checked, src, tgt, run_id, target_schema=schema, ranges=ranges, on_chunk=on_chunk)
