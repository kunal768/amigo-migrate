"""Cutover: the only code that renames or drops the live, previous and shadow
schemas (app / app_prev / app_next in the demo) outside a run. The names come
from the run's own config snapshot. Each operation is one transaction, and cutover and
rollback set amigo_meta.runs.status inside that same transaction.

    cutover       app -> app_prev, app_next -> app         status: cut_over
                  (into an empty target, with no app yet: app_next -> app)
    rollback      app -> app_next, app_prev -> app         status: rolled_back
                  (refused when there is no app_prev: nothing to swap back)
    reject        DROP SCHEMA app_next (frees the disk)      status: rejected
    discard_prev  DROP SCHEMA app_prev (after the user retypes the run id)
"""

from datetime import UTC, datetime

import psycopg
from psycopg import sql

from amigo.checker.config import Config, load_config
from amigo.engine import ledger
from amigo.engine.connections import connect_writer

LOCK_WAIT = "10s"


class CutoverError(RuntimeError):
    pass


def cutover(run_id: str, approved_by: str, approved_at: datetime | None = None, db: str = "target") -> None:
    """Swap the verified shadow schema in. Requires an approval (who and when)."""
    if not approved_by.strip():
        raise CutoverError("cutover requires the approver's name")
    approved_at = approved_at or datetime.now(UTC)
    with connect_writer(db, autocommit=True) as conn, conn.transaction():
        run = ledger.get_run(conn, run_id, for_update=True)
        LIVE, PREV, NEXT = schemas(run)
        if run.mode != "full" or run.status != "verified":
            raise CutoverError(f"run {run_id} is a {run.mode} run with status {run.status}; cutover needs a verified full run")
        _require(conn, exists=[NEXT], absent=[PREV],
                 hint=f"{PREV} already exists: roll back or discard-prev the previous cutover first")
        first = not schema_exists(conn, LIVE)  # an empty target: nothing to keep aside
        conn.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
        if not first:
            _rename(conn, LIVE, PREV)
        _rename(conn, NEXT, LIVE)
        _comment(conn, LIVE, f"amigo run {run_id}: approved by {approved_by} at {approved_at.isoformat()}"
                             + ("; the first live schema (the target had none)" if first else ""))
        ledger.set_run_status(conn, run_id, "cut_over")


def rollback(run_id: str, db: str = "target") -> None:
    """Swap the previous live schema back in; the rolled-back data moves to the shadow schema."""
    with connect_writer(db, autocommit=True) as conn, conn.transaction():
        run = ledger.get_run(conn, run_id, for_update=True)
        LIVE, PREV, NEXT = schemas(run)
        if run.status != "cut_over":
            raise CutoverError(f"run {run_id} is {run.status}; only a cut-over run can be rolled back")
        if not schema_exists(conn, PREV):
            raise CutoverError(f"{PREV} does not exist, so there is nothing to swap back: the cutover was into an "
                               f"empty target, or {PREV} was discarded. {LIVE} stays as it is")
        _require(conn, exists=[LIVE], absent=[NEXT],
                 hint=f"{NEXT} exists (a newer run is using it): finish or abandon that run first")
        conn.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
        _rename(conn, LIVE, NEXT)
        _rename(conn, PREV, LIVE)
        _comment(conn, LIVE, f"restored by rollback of amigo run {run_id} at {datetime.now(UTC).isoformat()}")
        ledger.set_run_status(conn, run_id, "rolled_back")


def reject(run_id: str, db: str = "target") -> None:
    """A person rejected the verified load: mark it rejected and drop the shadow schema."""
    with connect_writer(db, autocommit=True) as conn, conn.transaction():
        run = ledger.get_run(conn, run_id, for_update=True)
        _, _, NEXT = schemas(run)
        if run.mode != "full" or run.status != "verified":
            raise CutoverError(f"run {run_id} is a {run.mode} run with status {run.status}; only a verified full run "
                               "can be rejected")
        conn.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(NEXT)))
        ledger.set_run_status(conn, run_id, "rejected")


def discard_prev(run_id: str, typed_run_id: str, db: str = "target") -> None:
    """Drop the previous live schema, and with it the ability to roll back run_id.
    The caller must pass the run id exactly as the user retyped it."""
    if typed_run_id.strip() != run_id:
        raise CutoverError("the retyped run id does not match; nothing was dropped")
    with connect_writer(db, autocommit=True) as conn, conn.transaction():
        run = ledger.get_run(conn, run_id, for_update=True)
        _, PREV, _ = schemas(run)
        if run.status != "cut_over":
            raise CutoverError(f"run {run_id} is {run.status}; {PREV} belongs to the current cut-over run only")
        _require(conn, exists=[PREV], absent=[], hint="")
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(PREV)))


def schemas(run: ledger.Run) -> tuple[str, str, str]:
    """(live, previous, shadow) schema names for a run, from the config it ran with."""
    cfg = Config.model_validate(run.config_json) if run.config_json else load_config(run.config_path)
    return cfg.live_schema, cfg.prev_schema, run.target_schema


def schema_exists(conn: psycopg.Connection, name: str) -> bool:
    return conn.execute("SELECT to_regnamespace(%s) IS NOT NULL", (name,)).fetchone()[0]


def _require(conn, exists: list[str], absent: list[str], hint: str) -> None:
    for name in exists:
        if not schema_exists(conn, name):
            raise CutoverError(f"schema {name} does not exist")
    for name in absent:
        if schema_exists(conn, name):
            raise CutoverError(hint or f"schema {name} already exists")


def _rename(conn, old: str, new: str) -> None:
    conn.execute(sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(sql.Identifier(old), sql.Identifier(new)))


def _comment(conn, schema: str, text: str) -> None:
    conn.execute(sql.SQL("COMMENT ON SCHEMA {} IS {}").format(sql.Identifier(schema), sql.Literal(text)))
