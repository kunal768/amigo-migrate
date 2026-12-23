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
CREATE TABLE IF NOT EXISTS approvals (     -- an approved contract: the files' hashes when a person approved them
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                   TEXT NOT NULL,
    name                 TEXT NOT NULL,
    config_path          TEXT NOT NULL,     -- resolved path of configs/<name>.toml
    config_sha256        TEXT NOT NULL,     -- of the file's bytes
    checker_config_sha256 TEXT NOT NULL,    -- of the parsed config, as a run's snapshot holds it (resume)
    ddl_sha256           TEXT NOT NULL,     -- of the target DDL files the config names; 'pending' when they
                                            -- don't exist yet (drafted and approved on their own: ddl_approvals)
    task_path            TEXT NOT NULL,
    task_sha256          TEXT NOT NULL,
    approved_by          TEXT NOT NULL,
    requested_by         TEXT,              -- who asked for the draft (null: a hand-written contract)
    via                  TEXT NOT NULL,     -- review, cli, tags
    answers              TEXT NOT NULL DEFAULT '{}'   -- JSON: open question -> the person's answer
);
CREATE INDEX IF NOT EXISTS approvals_config ON approvals (config_path, id);
CREATE TABLE IF NOT EXISTS draft_requests (  -- who asked for each draft, for the two-person rule
    name          TEXT PRIMARY KEY,
    ts            TEXT NOT NULL,
    requested_by  TEXT NOT NULL,
    goal          TEXT NOT NULL,
    endpoint      TEXT NOT NULL,
    usage         TEXT NOT NULL DEFAULT '{}',  -- JSON
    drafted       TEXT NOT NULL DEFAULT '{}'   -- JSON: the contract as the model drafted it, before any edit
);
CREATE TABLE IF NOT EXISTS ddl_approvals (  -- a target DDL approved on its own (drafted for an empty target)
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL,
    name          TEXT NOT NULL,
    config_path   TEXT NOT NULL,     -- the contract whose target_ddl names these files
    approval_id   INTEGER NOT NULL,  -- the contract approval it was drafted from
    ddl_sha256    TEXT NOT NULL,     -- as contracts.ddl_sha256 computes it
    approved_by   TEXT NOT NULL,
    requested_by  TEXT,
    via           TEXT NOT NULL      -- review, cli
);
CREATE INDEX IF NOT EXISTS ddl_approvals_config ON ddl_approvals (config_path, id);
CREATE TABLE IF NOT EXISTS ddl_requests (  -- who asked for each DDL draft, for the two-person rule
    name          TEXT PRIMARY KEY,
    ts            TEXT NOT NULL,
    requested_by  TEXT NOT NULL,
    endpoint      TEXT NOT NULL,
    usage         TEXT NOT NULL DEFAULT '{}',  -- JSON
    notes         TEXT NOT NULL DEFAULT '{}',  -- JSON: the model's one-line reason per table
    drafted       TEXT NOT NULL DEFAULT '{}'   -- JSON: the files as the model drafted them, before any edit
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

JSON_FIELDS = {"budgets", "transforms", "sample_run_ids", "snapshot", "report", "result", "answers", "usage", "drafted",
               "notes"}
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

    # ------------------------------------------------------------------ approved contracts (milestone 5)

    def add_approval(self, **fields: Any) -> int:
        fields = {**fields, "ts": now()}
        with self._lock:
            cur = self._conn.execute(f"INSERT INTO approvals ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                                     [_dump(k, v) for k, v in fields.items()])
            return cur.lastrowid

    def latest_approval(self, config_path: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM approvals WHERE config_path = ? ORDER BY id DESC LIMIT 1",
                                     (config_path,)).fetchone()
        return _row(row)

    def get_approval(self, approval_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return _row(row)

    def set_draft_request(self, name: str, requested_by: str, goal: str, endpoint: str, usage: dict,
                          drafted: dict) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO draft_requests (name, ts, requested_by, goal, endpoint, usage, "
                               "drafted) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (name, now(), requested_by, goal, endpoint, json.dumps(usage), json.dumps(drafted)))

    def draft_request(self, name: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM draft_requests WHERE name = ?", (name,)).fetchone()
        return _row(row)

    def delete_draft_request(self, name: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM draft_requests WHERE name = ?", (name,))

    def add_ddl_approval(self, **fields: Any) -> int:
        fields = {**fields, "ts": now()}
        with self._lock:
            cur = self._conn.execute(f"INSERT INTO ddl_approvals ({', '.join(fields)}) VALUES "
                                     f"({', '.join('?' for _ in fields)})", list(fields.values()))
            return cur.lastrowid

    def latest_ddl_approval(self, config_path: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM ddl_approvals WHERE config_path = ? ORDER BY id DESC LIMIT 1",
                                     (config_path,)).fetchone()
        return _row(row)

    def get_ddl_approval(self, approval_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM ddl_approvals WHERE id = ?", (approval_id,)).fetchone()
        return _row(row)

    def set_ddl_request(self, name: str, requested_by: str, endpoint: str, usage: dict, notes: dict,
                        drafted: dict) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO ddl_requests (name, ts, requested_by, endpoint, usage, notes, "
                               "drafted) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (name, now(), requested_by, endpoint, json.dumps(usage), json.dumps(notes),
                                json.dumps(drafted)))

    def ddl_request(self, name: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM ddl_requests WHERE name = ?", (name,)).fetchone()
        return _row(row)

    def delete_ddl_request(self, name: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM ddl_requests WHERE name = ?", (name,))

    def add_audit(self, user: str, role: str, action: str, run_id: str | None, detail: dict) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO audit (ts, user, role, action, run_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
                               (now(), user, role, action, run_id, json.dumps(detail)))


def _row(row) -> dict | None:
    if row is None:
        return None
    return {k: (json.loads(row[k]) if k in JSON_FIELDS and row[k] else row[k]) for k in row.keys()}  # noqa: SIM118


def _dump(key: str, value: Any) -> Any:
    return json.dumps(value) if key in JSON_FIELDS and value is not None else value
