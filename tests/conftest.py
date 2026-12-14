"""Shared fixtures: a staging database loaded with landing copies of the source,
and a helper that runs a pair of transforms into app_next and checks the result.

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
from amigo.checker.report import MAX_KEY, MIN_KEY, Report
from amigo.checker.run import connect_readonly, run_checks
from amigo.engine import ddl
from amigo.engine.copy import copy_range
from amigo.engine.transform import bind

REPO = settings.REPO_ROOT
BUGS = REPO / "tests" / "planted_bugs"
LANDING_COPY_ROWS = 100_000  # key-range size per COPY while filling landing tables


@pytest.fixture(scope="session")
def cfg() -> Config:
    return load_config(REPO / "configs" / "demo.toml")


@pytest.fixture(scope="session")
def staging_with_landing(cfg: Config) -> None:
    """Copy every source table into staging's amigo_landing, streamed in key ranges."""
    with psycopg.connect(settings.staging_dsn()) as dst, psycopg.connect(settings.source_dsn()) as src:
        ddl.ensure_meta(dst)
        for table in cfg.tables:
            landing = ddl.create_landing_table(dst, src, table.source_table)
            lo, hi = src.execute(f"SELECT min({table.key}), max({table.key}) + 1 FROM {table.source_table}").fetchone()
            for start in range(lo, hi, LANDING_COPY_ROWS):
                copy_range(src, dst, table.source_table, landing, table.key, start, min(start + LANDING_COPY_ROWS, hi))
            dst.execute(f"ANALYZE {landing}")
        dst.commit()


@dataclass
class Outcome:
    run_id: str
    report: Report


def transform_files(customers: str = "correct.customers.sql", orders: str = "correct.orders.sql") -> dict[str, Path]:
    return {"customers": BUGS / customers, "orders": BUGS / orders}


def load_and_check(cfg: Config, files: dict[str, Path]) -> Outcome:
    """Rebuild app_next, run each table's transform over the whole key space
    (as one chunk, in FK order), then run the checker on read-only connections."""
    run_id = f"test-{uuid.uuid4()}"
    with psycopg.connect(settings.staging_dsn()) as conn:
        ddl.recreate_shadow_schema(conn, cfg.target_ddl.schema_file)
        conn.execute("TRUNCATE amigo_meta.rejected_rows")
        for table in cfg.tables:
            conn.execute(bind(files[table.name].read_text()), {"lo": MIN_KEY, "hi": MAX_KEY, "run_id": run_id})
        conn.commit()
    with connect_readonly(settings.source_dsn()) as src, connect_readonly(settings.staging_read_dsn()) as tgt:
        report = run_checks(cfg, src, tgt, run_id)
    return Outcome(run_id, report)
