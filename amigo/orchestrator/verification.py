"""Verify mode started from the API: the checker against a target loaded by another tool.

It uses the server's own read connections (the source, and the target or staging
read DSN), never a connection string from a request. Progress goes into the event
log, one `verify_plan` event with every chunk range and one `verify_chunk` event per
chunk, so the UI can draw the grid while the check runs.
"""

import hashlib
import json
import uuid

import psycopg

from amigo import settings
from amigo.checker.checks import ChunkOutcome
from amigo.checker.config import Config, load_config
from amigo.checker.report import KeyRange
from amigo.checker.verify import Quarantine, VerifyRefused, verify
from amigo.orchestrator.store import Store

DATABASES = {"target": settings.target_read_dsn, "staging": settings.staging_read_dsn}
FINAL = {"PASSED", "FAILED", "ERROR"}


def load_run_id(store: Store, run_id: str | None) -> str | None:
    """The run id the quarantine table holds: an orchestrated run (`mig-...`) quarantines rows under its
    load's engine run id, so look that up; any other id (an `amigo load`, another tool's) is used as is."""
    if not run_id or not run_id.startswith("mig-"):
        return run_id
    try:
        run = store.get_run(run_id)
    except LookupError:
        raise ValueError(f"no run {run_id}") from None
    if not run.get("load_run_id"):
        raise ValueError(f"run {run_id} has not loaded the target, so it quarantined nothing there")
    return run["load_run_id"]


def create(store: Store, config_path: str, db: str, schema: str, quarantine_table: str | None,
           quarantine_run_id: str | None, started_by: str) -> str:
    if db not in DATABASES:
        raise ValueError(f"unknown database {db!r}; expected one of {sorted(DATABASES)}")
    cfg = load_config(config_path)
    snapshot = cfg.model_dump(mode="json")
    ver_id = f"ver-{uuid.uuid4().hex[:12]}"
    store.create_verification(
        id=ver_id, state="QUEUED", config_path=config_path, db=db, target_schema=schema,
        quarantine_table=quarantine_table, quarantine_run_id=quarantine_run_id, started_by=started_by,
        snapshot=snapshot, config_hash=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest())
    return ver_id


def run(store: Store, ver_id: str) -> str:
    """Run one queued verification to the end. Returns its final state."""
    v = store.get_verification(ver_id)
    cfg = Config.model_validate(v["snapshot"])  # the config as it was when the verification was started
    store.update_verification(ver_id, state="RUNNING")

    def on_plan(ranges: dict[str, list[KeyRange]]) -> None:
        store.add_event(ver_id, "RUNNING", 0, "verify_plan",
                        {"tables": {t: [[r.lo, r.hi] for r in rs] for t, rs in ranges.items()}})

    def on_chunk(table: str, seq: int, outcome: ChunkOutcome) -> None:
        failed = [name for name, f in (("row_count", outcome.row_count), ("content_hash", outcome.content_hash),
                                       ("quarantine", outcome.quarantine)) if f]
        store.add_event(ver_id, "RUNNING", 0, "verify_chunk", {"table": table, "seq": seq, "failed": failed})

    try:
        report = verify(cfg, settings.source_dsn(), DATABASES[v["db"]](), v["target_schema"],
                        Quarantine(v["quarantine_table"], v["quarantine_run_id"]), report_id=ver_id,
                        on_plan=on_plan, on_chunk=on_chunk)
    except VerifyRefused as exc:
        return _end(store, ver_id, "ERROR", error=f"refused: {exc}")
    except psycopg.Error as exc:  # the first line only: the rest can quote row values
        return _end(store, ver_id, "ERROR", error=f"database error: {str(exc).strip().splitlines()[0]}")
    return _end(store, ver_id, "PASSED" if report.passed else "FAILED", report=report.model_dump(mode="json"))


def chunks(store: Store, ver_id: str) -> list[dict]:
    """Each table's chunks with their status so far: pending, done or failed."""
    plan = store.events(ver_id, "verify_plan")
    if not plan:
        return []
    status = {(e["payload"]["table"], e["payload"]["seq"]): e["payload"]["failed"]
              for e in store.events(ver_id, "verify_chunk")}
    out = []
    for table, ranges in plan[-1]["payload"]["tables"].items():
        rows = []
        for seq, (lo, hi) in enumerate(ranges):
            failed = status.get((table, seq))
            rows.append({"seq": seq, "lo": lo, "hi": hi, "failed": failed or [],
                         "status": "pending" if failed is None else ("failed" if failed else "done")})
        out.append({"table": table, "chunks": rows})
    return out


def _end(store: Store, ver_id: str, state: str, **fields) -> str:
    store.update_verification(ver_id, state=state, **fields)
    store.add_event(ver_id, state, 0, "verify_finished", {"state": state})
    return state
