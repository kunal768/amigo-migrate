"""Run state, events and the audit log, in SQLite."""

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id             TEXT PRIMARY KEY,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    state          TEXT NOT NULL,
    config_path    TEXT NOT NULL,
    task_path      TEXT NOT NULL,
    endpoint       TEXT NOT NULL,
    locality       TEXT NOT NULL,
    policy         TEXT NOT NULL,
    use_tools      INTEGER NOT NULL,
    attempt        INTEGER NOT NULL DEFAULT 0,
    max_attempts   INTEGER NOT NULL,
    budgets        TEXT NOT NULL,          -- JSON
    tokens         INTEGER NOT NULL DEFAULT 0,
    cost_usd       REAL NOT NULL DEFAULT 0,
    wall_seconds   REAL NOT NULL DEFAULT 0,
    failure_reason TEXT,
    failure_detail TEXT,
    transforms     TEXT,                   -- JSON {table: sql}, latest attempt
    last_feedback  TEXT,                   -- policy-filtered text, for resume
    sample_run_ids TEXT NOT NULL DEFAULT '[]',
    load_run_id    TEXT,
    started_by     TEXT,
    dry_run        INTEGER NOT NULL DEFAULT 0,
    snapshot       TEXT,                   -- JSON: checker config, endpoint, budgets, task text
    config_hash    TEXT,                   -- sha256 of the snapshot
    sabotage       INTEGER NOT NULL DEFAULT 0  -- demo: the stub submits planted bug 1 on attempt 1
);
CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id   TEXT NOT NULL,
    ts       TEXT NOT NULL,
    state    TEXT NOT NULL,
    attempt  INTEGER NOT NULL,
    type     TEXT NOT NULL,
    payload  TEXT NOT NULL                 -- JSON
);
CREATE INDEX IF NOT EXISTS events_run ON events (run_id, id);
CREATE TABLE IF NOT EXISTS verifications (   -- verify mode runs started from the API
    id                TEXT PRIMARY KEY,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    state             TEXT NOT NULL,          -- QUEUED, RUNNING, PASSED, FAILED, ERROR
    config_path       TEXT NOT NULL,
    db                TEXT NOT NULL,          -- which configured read connection: target or staging
    target_schema     TEXT NOT NULL,
    quarantine_table  TEXT,
    quarantine_run_id TEXT,
    started_by        TEXT,
    snapshot          TEXT,                   -- JSON: the checker config used
    config_hash       TEXT,
    report            TEXT,                   -- JSON: the checker report
    error             TEXT                    -- why it couldn't run (first line only)
);
CREATE TABLE IF NOT EXISTS evaluations (   -- amigo eval: one endpoint against an evaluation suite
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    state       TEXT NOT NULL,          -- RUNNING, FINISHED, INTERRUPTED
    suite       TEXT NOT NULL,
    endpoint    TEXT NOT NULL,
    model       TEXT NOT NULL,
    mode        TEXT NOT NULL,          -- tools or fenced
    started_by  TEXT,
    result      TEXT                    -- JSON in the amigo-eval/1 format (docs/evaluation.md)
);
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    user    TEXT NOT NULL,
    role    TEXT NOT NULL,
    action  TEXT NOT NULL,
    run_id  TEXT,
    detail  TEXT NOT NULL DEFAULT '{}'
);
"""

JSON_FIELDS = {"budgets", "transforms", "sample_run_ids", "snapshot", "report", "result"}
# Columns added after the first release, for state databases created earlier.
MIGRATIONS = {"runs": {"dry_run": "INTEGER NOT NULL DEFAULT 0", "snapshot": "TEXT", "config_hash": "TEXT",
                      "sabotage": "INTEGER NOT NULL DEFAULT 0"}}


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, path: str | Path):
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()  # engine workers emit events from threads
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")  # the API reads while a run writes
            self._conn.executescript(SCHEMA)
            for table, columns in MIGRATIONS.items():
                have = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                for name, decl in columns.items():
                    if name not in have:
                        self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def create_run(self, **fields: Any) -> None:
        fields = {**fields, "created_at": now(), "updated_at": now()}
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        with self._lock:
            self._conn.execute(f"INSERT INTO runs ({cols}) VALUES ({marks})", [_dump(k, v) for k, v in fields.items()])

    def update_run(self, run_id: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE runs SET {sets} WHERE id = ?", [*(_dump(k, v) for k, v in fields.items()), run_id])

    def get_run(self, run_id: str) -> dict:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise LookupError(f"no run {run_id}")
        return {k: (json.loads(row[k]) if k in JSON_FIELDS and row[k] else row[k]) for k in row.keys()}  # noqa: SIM118 (sqlite3.Row)

    def create_verification(self, **fields: Any) -> None:
        fields = {**fields, "created_at": now(), "updated_at": now()}
        with self._lock:
            self._conn.execute(f"INSERT INTO verifications ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                               [_dump(k, v) for k, v in fields.items()])

    def update_verification(self, ver_id: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE verifications SET {sets} WHERE id = ?",
                               [*(_dump(k, v) for k, v in fields.items()), ver_id])

    def get_verification(self, ver_id: str) -> dict:
        with self._lock:
            row = self._conn.execute("SELECT * FROM verifications WHERE id = ?", (ver_id,)).fetchone()
        if row is None:
            raise LookupError(f"no verification {ver_id}")
        return {k: (json.loads(row[k]) if k in JSON_FIELDS and row[k] else row[k]) for k in row.keys()}  # noqa: SIM118

    def list_verifications(self, limit: int = 200) -> list[dict]:
        with self._lock:
            ids = [r[0] for r in self._conn.execute(
                "SELECT id FROM verifications ORDER BY created_at DESC LIMIT ?", (limit,))]
        return [self.get_verification(i) for i in ids]

    def create_evaluation(self, **fields: Any) -> None:
        fields = {**fields, "created_at": now(), "updated_at": now()}
        with self._lock:
            self._conn.execute(f"INSERT INTO evaluations ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                               [_dump(k, v) for k, v in fields.items()])

    def update_evaluation(self, eval_id: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE evaluations SET {sets} WHERE id = ?",
                               [*(_dump(k, v) for k, v in fields.items()), eval_id])

    def get_evaluation(self, eval_id: str) -> dict:
        with self._lock:
            row = self._conn.execute("SELECT * FROM evaluations WHERE id = ?", (eval_id,)).fetchone()
        if row is None:
            raise LookupError(f"no evaluation {eval_id}")
        return {k: (json.loads(row[k]) if k in JSON_FIELDS and row[k] else row[k]) for k in row.keys()}  # noqa: SIM118

    def list_evaluations(self, limit: int = 200) -> list[dict]:
        with self._lock:
            ids = [r[0] for r in self._conn.execute(
                "SELECT id FROM evaluations ORDER BY created_at DESC LIMIT ?", (limit,))]
        return [self.get_evaluation(i) for i in ids]

    def add_event(self, run_id: str, state: str, attempt: int, type_: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (run_id, ts, state, attempt, type, payload) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, now(), state, attempt, type_, json.dumps(payload, default=str)),
            )

    def events(self, run_id: str, type_: str | None = None) -> list[dict]:
        sql = "SELECT * FROM events WHERE run_id = ?" + (" AND type = ?" if type_ else "") + " ORDER BY id"
        with self._lock:
            rows = self._conn.execute(sql, (run_id, type_) if type_ else (run_id,)).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def list_runs(self, limit: int = 200) -> list[dict]:
        with self._lock:
            ids = [r[0] for r in self._conn.execute("SELECT id FROM runs ORDER BY created_at DESC LIMIT ?", (limit,))]
        return [self.get_run(i) for i in ids]

    def events_after(self, run_id: str, after_id: int, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events WHERE run_id = ? AND id > ? ORDER BY id LIMIT ?",
                                      (run_id, after_id, limit)).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def audit(self, run_id: str | None = None, limit: int = 1000) -> list[dict]:
        sql = "SELECT * FROM audit" + (" WHERE run_id = ?" if run_id else "") + " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (run_id, limit) if run_id else (limit,)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]

    def add_audit(self, user: str, role: str, action: str, run_id: str | None, detail: dict) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO audit (ts, user, role, action, run_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
                               (now(), user, role, action, run_id, json.dumps(detail)))


def _dump(key: str, value: Any) -> Any:
    return json.dumps(value) if key in JSON_FIELDS and value is not None else value
