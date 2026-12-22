"""`amigo prune`: delete the quarantined rows and chunk ledger rows of finished runs.

amigo_meta.rejected_rows and amigo_meta.chunks keep every run's rows as an
audit record, including runs that failed, so they grow without limit. Pruning
deletes those rows for runs in a final state whose status last changed more
than the given age ago. The run's own row in amigo_meta.runs stays, with its
status, transforms and final report, so the run's history is kept.

A run that is loading, loaded or verified (waiting for approval) is never
touched, whatever its age.
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta

import psycopg

FINAL_STATUSES = ("failed", "abandoned", "rejected", "rolled_back", "cut_over")
_AGE = re.compile(r"^(\d+)([hdw])$")
_UNITS = {"h": "hours", "d": "days", "w": "weeks"}


def parse_age(text: str) -> timedelta:
    """'12h', '30d' or '4w'."""
    m = _AGE.match(text.strip())
    if not m or int(m.group(1)) == 0:
        raise ValueError(f"invalid age {text!r}: use a whole number of hours, days or weeks, such as 30d")
    return timedelta(**{_UNITS[m.group(2)]: int(m.group(1))})


@dataclass
class PrunedRun:
    run_id: str
    status: str
    finished_at: str
    chunks: int
    rejected_rows: int


@dataclass
class PruneResult:
    dry_run: bool
    older_than: str
    runs: list[PrunedRun] = field(default_factory=list)

    @property
    def chunks(self) -> int:
        return sum(r.chunks for r in self.runs)

    @property
    def rejected_rows(self) -> int:
        return sum(r.rejected_rows for r in self.runs)


def prune(conn: psycopg.Connection, older_than: timedelta, dry_run: bool = False) -> PruneResult:
    """Delete (or, with dry_run, only count) the rows of finished runs, in one transaction.

    `conn` is the destination's write connection (amigo_writer), not in autocommit.
    """
    result = PruneResult(dry_run=dry_run, older_than=str(older_than))
    if conn.execute("SELECT to_regclass('amigo_meta.runs') IS NULL").fetchone()[0]:
        return result  # nothing has run on this database yet
    has_rejected = conn.execute("SELECT to_regclass('amigo_meta.rejected_rows') IS NOT NULL").fetchone()[0]
    # FOR UPDATE: a rollback (cut_over -> rolled_back) waits for us, and we see the status it commits.
    runs = conn.execute(
        """
        SELECT run_id, status, updated_at FROM amigo_meta.runs
        WHERE status = ANY(%s) AND updated_at < now() - %s
        ORDER BY updated_at, run_id
        FOR UPDATE
        """,
        (list(FINAL_STATUSES), older_than),
    ).fetchall()
    for run_id, status, updated_at in runs:
        if dry_run:
            chunks = conn.execute("SELECT count(*) FROM amigo_meta.chunks WHERE run_id = %s", (run_id,)).fetchone()[0]
            rejected = conn.execute("SELECT count(*) FROM amigo_meta.rejected_rows WHERE run_id = %s",
                                    (run_id,)).fetchone()[0] if has_rejected else 0
        else:
            chunks = conn.execute("DELETE FROM amigo_meta.chunks WHERE run_id = %s", (run_id,)).rowcount
            rejected = conn.execute("DELETE FROM amigo_meta.rejected_rows WHERE run_id = %s",
                                    (run_id,)).rowcount if has_rejected else 0
        if chunks or rejected:
            result.runs.append(PrunedRun(run_id, status, updated_at.isoformat(), chunks, rejected))
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return result
