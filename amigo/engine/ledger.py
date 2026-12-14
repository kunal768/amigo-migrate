"""The ledger: amigo_meta.runs and amigo_meta.chunks, in the destination database.

A chunk's ledger row is updated in the same transaction as its data, so a
chunk is either fully written and marked done, or neither.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from amigo.engine.plan import Chunk

RUN_STATUSES = ("loading", "loaded", "failed", "verified", "cut_over", "rolled_back", "abandoned", "rejected")

DDL = """
CREATE TABLE IF NOT EXISTS amigo_meta.runs (
    run_id            text PRIMARY KEY,
    config_path       text        NOT NULL,
    config_name       text        NOT NULL,
    mode              text        NOT NULL CHECK (mode IN ('full', 'sample')),
    target_schema     text        NOT NULL,
    workers           int         NOT NULL,
    transforms        jsonb       NOT NULL,   -- {table: sql}, exactly as run
    transforms_sha256 text        NOT NULL,
    status            text        NOT NULL,
    report            jsonb,                  -- final checker report
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS amigo_meta.chunks (
    run_id        text   NOT NULL REFERENCES amigo_meta.runs (run_id),
    table_name    text   NOT NULL,
    seq           int    NOT NULL,
    lo            bigint NOT NULL,
    hi            bigint NOT NULL,
    status        text   NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'done', 'failed', 'error')),
    source_rows   bigint,
    loaded_rows   bigint,
    rejected_rows bigint,
    source_hash   text,
    target_hash   text,
    worker        text,
    started_at    timestamptz,
    finished_at   timestamptz,
    error         text,          -- SQL error from the transform
    failure       jsonb,         -- checker failures, keyed by check name
    PRIMARY KEY (run_id, table_name, seq)
);
-- Upgrades for ledgers created by earlier versions.
ALTER TABLE amigo_meta.runs ADD COLUMN IF NOT EXISTS config_json jsonb;  -- the checker config this run uses
ALTER TABLE amigo_meta.runs DROP CONSTRAINT IF EXISTS runs_status_check;
ALTER TABLE amigo_meta.runs ADD CONSTRAINT runs_status_check CHECK (status IN (
    'loading', 'loaded', 'failed', 'verified', 'cut_over', 'rolled_back', 'abandoned', 'rejected'));
"""


@dataclass
class Run:
    run_id: str
    config_path: str
    config_name: str
    mode: str
    target_schema: str
    workers: int
    transforms: dict[str, str]
    status: str
    report: dict | None
    config_json: dict | None = None


def ensure_tables(conn: psycopg.Connection) -> None:
    conn.execute(DDL)


def transforms_sha256(transforms: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(transforms, sort_keys=True).encode()).hexdigest()


def create_run(conn: psycopg.Connection, run: Run, chunks: list[Chunk]) -> None:
    """Insert the run and every planned chunk (all pending), in the caller's transaction."""
    conn.execute(
        """
        INSERT INTO amigo_meta.runs (run_id, config_path, config_name, mode, target_schema,
                                     workers, transforms, transforms_sha256, status, config_json)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'loading', %s)
        """,
        (run.run_id, run.config_path, run.config_name, run.mode, run.target_schema, run.workers,
         Jsonb(run.transforms), transforms_sha256(run.transforms), Jsonb(run.config_json)),
    )
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO amigo_meta.chunks (run_id, table_name, seq, lo, hi) VALUES (%s, %s, %s, %s, %s)",
            [(run.run_id, c.table, c.seq, c.lo, c.hi) for c in chunks],
        )


def get_run(conn: psycopg.Connection, run_id: str, for_update: bool = False) -> Run:
    sql = "SELECT * FROM amigo_meta.runs WHERE run_id = %s" + (" FOR UPDATE" if for_update else "")
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(sql, (run_id,)).fetchone()
    if row is None:
        raise LookupError(f"no run {run_id} in amigo_meta.runs")
    return Run(**{k: row[k] for k in Run.__dataclass_fields__})


def set_run_status(conn: psycopg.Connection, run_id: str, status: str, report: dict | None = None) -> None:
    assert status in RUN_STATUSES, status
    conn.execute(
        "UPDATE amigo_meta.runs SET status = %s, report = COALESCE(%s, report), updated_at = now() WHERE run_id = %s",
        (status, Jsonb(report) if report is not None else None, run_id),
    )


def blocking_runs(conn: psycopg.Connection, target_schema: str) -> list[tuple[str, str, str]]:
    """Runs that a new run must not trample: interrupted loads, and full runs
    whose app_next is loaded or verified and waiting for finalize/approval."""
    return conn.execute(
        """
        SELECT run_id, mode, status FROM amigo_meta.runs
        WHERE target_schema = %s
          AND (status = 'loading' OR (mode = 'full' AND status IN ('loaded', 'verified')))
        ORDER BY created_at
        """,
        (target_schema,),
    ).fetchall()


def claim(conn: psycopg.Connection, run_id: str, table: str, wait: bool = False,
          below_seq: int | None = None) -> Chunk | None:
    """Lock the next pending chunk of `table` for this transaction.

    The row lock *is* the claim: if the worker dies, Postgres releases it and
    the chunk is simply pending again. `wait=True` blocks on chunks another
    (possibly dying) session still holds, instead of skipping them.
    `below_seq` limits claims to chunks before a known failure (fail-fast).
    """
    lock = "FOR UPDATE" if wait else "FOR UPDATE SKIP LOCKED"
    row = conn.execute(
        f"""
        SELECT seq, lo, hi FROM amigo_meta.chunks
        WHERE run_id = %s AND table_name = %s AND status = 'pending'
          AND (%s::int IS NULL OR seq < %s::int)
        ORDER BY seq LIMIT 1 {lock}
        """,
        (run_id, table, below_seq, below_seq),
    ).fetchone()
    return Chunk(table, *row) if row else None


def mark_done(conn: psycopg.Connection, run_id: str, chunk: Chunk, worker: str, digests: dict[str, Any]) -> None:
    conn.execute(
        """
        UPDATE amigo_meta.chunks
        SET status = 'done', worker = %(worker)s, started_at = now(), finished_at = clock_timestamp(),
            source_rows = %(source_rows)s, loaded_rows = %(loaded_rows)s, rejected_rows = %(rejected_rows)s,
            source_hash = %(source_hash)s, target_hash = %(target_hash)s
        WHERE run_id = %(run_id)s AND table_name = %(table)s AND seq = %(seq)s
        """,
        {"run_id": run_id, "table": chunk.table, "seq": chunk.seq, "worker": worker, **digests},
    )


def mark_failed(
    conn: psycopg.Connection, run_id: str, chunk: Chunk, worker: str, *, error: str | None = None,
    failure: dict | None = None,
) -> None:
    """Record a chunk whose transaction was rolled back: a SQL error or a failed check."""
    conn.execute(
        """
        UPDATE amigo_meta.chunks
        SET status = %s, worker = %s, finished_at = clock_timestamp(), error = %s, failure = %s
        WHERE run_id = %s AND table_name = %s AND seq = %s AND status = 'pending'
        """,
        ("error" if error else "failed", worker, error, Jsonb(failure) if failure else None,
         run_id, chunk.table, chunk.seq),
    )


def count_by_status(conn: psycopg.Connection, run_id: str, table: str | None = None) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT status, count(*) FROM amigo_meta.chunks
        WHERE run_id = %s AND (%s::text IS NULL OR table_name = %s)
        GROUP BY status
        """,
        (run_id, table, table),
    ).fetchall()
    return dict(rows)
