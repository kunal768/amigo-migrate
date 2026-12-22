"""Run every check in a config and assemble the report."""

from collections.abc import Callable
from datetime import UTC, datetime

import psycopg
from psycopg import IsolationLevel

from amigo.checker.checks import (
    ChunkOutcome,
    check_chunk,
    check_invariant,
    compare_quarantine,
    compare_row_count,
    plan_ranges,
    quarantine_key_diff,
    sample_mismatches,
    source_digest,
    target_digest,
)
from amigo.checker.config import Config, Invariant, Table
from amigo.checker.report import MAX_KEY, MIN_KEY, CheckKind, CheckResult, Failure, KeyRange, Report

# Called after each chunk is checked: (table, index of the range, outcome). Progress only.
ChunkCallback = Callable[[str, int, ChunkOutcome], None]

MAX_FAILURES_LISTED = 20
MAX_FAILURES_EXPLAINED = 3  # chunks per check that get sample rows / key lists
WHOLE_TABLE = KeyRange(lo=MIN_KEY, hi=MAX_KEY)


def connect_readonly(dsn: str) -> psycopg.Connection:
    """A read-only, repeatable-read connection in UTC: every query in one run
    of the checker sees the same snapshot, and timestamps print the same way."""
    conn = psycopg.connect(dsn, options="-c TimeZone=UTC")
    conn.isolation_level = IsolationLevel.REPEATABLE_READ
    conn.read_only = True
    return conn


def run_checks(
    cfg: Config,
    src: psycopg.Connection,
    tgt: psycopg.Connection,
    run_id: str,
    target_schema: str | None = None,
    ranges: dict[str, list[KeyRange]] | None = None,
    on_chunk: ChunkCallback | None = None,
) -> Report:
    """Check `target_schema` (default: the config's, usually app_next) against the source.

    `ranges` lets the engine pass its own chunk boundaries; otherwise the
    checker plans its own from the source.
    """
    schema = target_schema or cfg.target_schema
    started = datetime.now(UTC)
    checks: list[CheckResult] = []
    for table in cfg.tables:
        table_ranges = (ranges or {}).get(table.name) or plan_ranges(src, table, cfg)
        checks += check_table(src, tgt, cfg, table, schema, run_id, table_ranges, on_chunk)
    checks += [invariant_result(src, tgt, cfg, inv, schema) for inv in cfg.invariants]
    passed = sum(c.passed for c in checks)
    return Report(
        config_name=cfg.name,
        run_id=run_id,
        target_schema=schema,
        started_at=started,
        finished_at=datetime.now(UTC),
        passed=passed == len(checks),
        checks_passed=passed,
        checks_total=len(checks),
        checks=checks,
    )


def check_table(
    src: psycopg.Connection,
    tgt: psycopg.Connection,
    cfg: Config,
    table: Table,
    schema: str,
    run_id: str,
    ranges: list[KeyRange],
    on_chunk: ChunkCallback | None = None,
) -> list[CheckResult]:
    """Per-chunk checks for every range, plus whole-table counts and quarantine set."""
    outcomes = []
    for i, rng in enumerate(ranges):
        outcomes.append(check_chunk(src, tgt, cfg, table, schema, run_id, rng))
        if on_chunk:
            on_chunk(table.name, i, outcomes[-1])
    if cfg.source.kind == "mongodb":
        from amigo.checker import documents

        whole_src, whole_tgt = documents.whole_table(src, tgt, cfg, table, schema, run_id)
    else:
        whole_src = source_digest(src, cfg, table, WHOLE_TABLE, with_rows=False)
        whole_tgt = target_digest(tgt, cfg, table, schema, run_id, WHOLE_TABLE, with_rows=False)

    row_count = _result(
        table, "row_count", outcomes, [o.row_count for o in outcomes],
        whole=compare_row_count(table, None, whole_src, whole_tgt),
        source_value=round(whole_src.total * table.expected_ratio),
        target_value=whole_tgt.loaded + whole_tgt.rejected,
        description="source rows = loaded + quarantined, per chunk and in total",
    )
    content = _result(
        table, "content_hash", outcomes, [o.content_hash for o in outcomes],
        description="normalized row contents hash the same, per chunk",
    )
    quarantine = _result(
        table, "quarantine", outcomes, [o.quarantine for o in outcomes],
        whole=compare_quarantine(table, None, whole_src, whole_tgt),
        source_value=whole_src.orphans,
        target_value=whole_tgt.rejected,
        description="quarantined keys = orphan keys found by the checker, per chunk and in total",
    )
    _explain_content(src, tgt, cfg, table, schema, content)
    _explain_quarantine(src, tgt, cfg, table, run_id, quarantine)
    return [row_count, content, quarantine]


def invariant_result(src: psycopg.Connection, tgt: psycopg.Connection, cfg: Config, inv: Invariant, schema: str) -> CheckResult:
    passed, expected, actual = check_invariant(src, tgt, cfg, inv, schema)
    failures = [] if passed else [
        Failure(key_range=None, message=f"invariant {inv.name}: expected {expected}, found {actual}",
                source_value=expected, target_value=actual)
    ]
    return CheckResult(
        name=f"invariant.{inv.name}", kind="invariant", description=inv.description,
        passed=passed, source_value=expected, target_value=actual, failures=failures,
    )


def _result(
    table: Table,
    kind: CheckKind,
    outcomes: list[ChunkOutcome],
    chunk_failures: list[Failure | None],
    whole: Failure | None = None,
    source_value=None,
    target_value=None,
    description: str = "",
) -> CheckResult:
    failures = [f for f in chunk_failures if f] + ([whole] if whole else [])
    return CheckResult(
        name=f"{table.name}.{kind}",
        kind=kind,
        table=table.name,
        description=description,
        passed=not failures,
        chunks_checked=len(outcomes),
        chunks_failed=sum(1 for f in chunk_failures if f),
        source_value=source_value,
        target_value=target_value,
        failures=failures[:MAX_FAILURES_LISTED],
        failures_not_shown=max(0, len(failures) - MAX_FAILURES_LISTED),
    )


def _explain_content(src, tgt, cfg: Config, table: Table, schema: str, result: CheckResult) -> None:
    """Attach sample differing rows to the first few failing chunks."""
    for failure in [f for f in result.failures if f.key_range][:MAX_FAILURES_EXPLAINED]:
        failure.samples = sample_mismatches(src, tgt, cfg, table, schema, failure.key_range)


def _explain_quarantine(src, tgt, cfg: Config, table: Table, run_id: str, result: CheckResult) -> None:
    """Attach the exact missing / wrongly quarantined keys to the first few failing chunks."""
    for failure in [f for f in result.failures if f.key_range][:MAX_FAILURES_EXPLAINED]:
        missing, wrong = quarantine_key_diff(src, tgt, cfg, table, run_id, failure.key_range)
        failure.missing_from_quarantine, failure.wrongly_quarantined = missing, wrong
