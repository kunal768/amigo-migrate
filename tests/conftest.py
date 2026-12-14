"""Shared fixtures: a staging database loaded with landing copies of the source,
and a helper that runs a pair of transforms into app_next, chunk by chunk with
real chunk boundaries, and checks the result.

M2 replaces this sequential loop with the real chunk engine (4 workers).

These tests need the Docker databases (`docker compose up -d --wait`). If they
aren't running, the tests error out; they are never skipped.
"""

import uuid
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest

from amigo import settings
from amigo.checker.config import Config, load_config
from amigo.checker.report import Report
from amigo.checker.run import connect_readonly, run_checks
from amigo.engine import ddl
from amigo.engine.copy import copy_range
from amigo.engine.plan import plan_chunks
from amigo.engine.transform import bind

REPO = settings.REPO_ROOT
BUGS = REPO / "tests" / "planted_bugs"
LANDING_COPY_ROWS = 100_000  # key-range size per COPY while filling landing tables


@pytest.fixture(scope="session")
def cfg() -> Config:
    return load_config(REPO / "configs" / "demo.toml")


def fill_staging_landing(cfg: Config) -> None:
    """Make staging's amigo_landing a complete copy of the source.

    The engine (M2) rebuilds these tables for its own runs, so this checks the
    row counts before every use and refills only when they don't match.
    """
    with psycopg.connect(settings.staging_dsn()) as dst, psycopg.connect(settings.source_dsn()) as src:
        ddl.ensure_meta(dst)
        for table in cfg.tables:
            landing = f"amigo_landing.{table.source_table.split('.')[1]}"
            want = src.execute(f"SELECT count(*) FROM {table.source_table}").fetchone()[0]
            exists = dst.execute("SELECT to_regclass(%s) IS NOT NULL", (landing,)).fetchone()[0]
            if exists and dst.execute(f"SELECT count(*) FROM {landing}").fetchone()[0] == want:
                continue
            ddl.create_landing_table(dst, src, table.source_table)
            lo, hi = src.execute(f"SELECT min({table.key}), max({table.key}) + 1 FROM {table.source_table}").fetchone()
            for start in range(lo, hi, LANDING_COPY_ROWS):
                copy_range(src, dst, table.source_table, landing, table.key, start, min(start + LANDING_COPY_ROWS, hi))
            dst.execute(f"ANALYZE {landing}")
        dst.commit()


@pytest.fixture(scope="session")
def staging_with_landing(cfg: Config) -> None:
    fill_staging_landing(cfg)


@dataclass
class Outcome:
    run_id: str
    errors: dict[str, str]  # table -> SQL error message, if its transform failed to execute
    report: Report | None  # None when a transform failed to execute


def assert_executed(outcome: Outcome) -> Report:
    """A transform that crashed proves nothing about the checker: fail loudly first."""
    assert not outcome.errors, f"transform raised a SQL error instead of running: {outcome.errors}"
    assert outcome.report is not None
    return outcome.report


def transform_files(customers: str = "correct.customers.sql", orders: str = "correct.orders.sql") -> dict[str, Path]:
    return {"customers": BUGS / customers, "orders": BUGS / orders}


def load_and_check(cfg: Config, files: dict[str, Path]) -> Outcome:
    """Rebuild app_next, run each table's transform chunk by chunk (tables in FK
    order), then run the checker on read-only connections.

    A SQL error is recorded, not raised, so tests can assert on it explicitly.
    """
    run_id = f"test-{uuid.uuid4()}"
    errors: dict[str, str] = {}
    fill_staging_landing(cfg)
    with psycopg.connect(settings.source_dsn()) as src:
        chunks = {t.name: plan_chunks(src, t.name, t.source_table, t.key, t.chunk_rows) for t in cfg.tables}
    with psycopg.connect(settings.staging_dsn()) as conn:
        ddl.recreate_shadow_schema(conn, cfg.target_ddl.schema_file)
        conn.execute("TRUNCATE amigo_meta.rejected_rows")
        conn.commit()
        for table in cfg.tables:
            statement = bind(files[table.name].read_text())
            try:
                for chunk in chunks[table.name]:
                    conn.execute(statement, {"lo": chunk.lo, "hi": chunk.hi, "run_id": run_id})
                conn.commit()
            except psycopg.Error as exc:
                conn.rollback()
                errors[table.name] = str(exc).strip()
                break
    if errors:
        return Outcome(run_id, errors, None)
    with connect_readonly(settings.source_dsn()) as src, connect_readonly(settings.staging_read_dsn()) as tgt:
        report = run_checks(cfg, src, tgt, run_id)
    return Outcome(run_id, errors, report)
