"""The checker's JSON report. Pydantic models, so it round-trips cleanly."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

CheckKind = Literal["row_count", "content_hash", "quarantine", "invariant", "constraint"]

# Sentinels for "the whole key space": the first chunk starts at MIN_KEY and
# the last ends at MAX_KEY, so a target row with an invented key still lands
# in some chunk and gets compared.
MIN_KEY = -(2**63)
MAX_KEY = 2**63 - 1


class KeyRange(BaseModel):
    lo: int  # inclusive
    hi: int  # exclusive

    def label(self) -> str:
        lo = "-inf" if self.lo == MIN_KEY else str(self.lo)
        hi = "+inf" if self.hi == MAX_KEY else str(self.hi)
        return f"[{lo}, {hi})"


class Sample(BaseModel):
    """One row that differs. A side is None when the row is missing there."""

    key: int
    source: dict[str, Any] | None
    target: dict[str, Any] | None


class Failure(BaseModel):
    """Where a check failed: a chunk (key_range) or the whole table (None)."""

    key_range: KeyRange | None
    message: str
    source_value: Any = None
    target_value: Any = None
    samples: list[Sample] = []
    missing_from_quarantine: list[int] = []  # orphans the transform did not quarantine
    wrongly_quarantined: list[int] = []  # quarantined keys that are not orphans


class CheckResult(BaseModel):
    name: str  # e.g. "customers.content_hash" or "invariant.order_status_counts"
    kind: CheckKind
    table: str | None = None
    description: str = ""
    passed: bool
    chunks_checked: int | None = None
    chunks_failed: int | None = None
    source_value: Any = None
    target_value: Any = None
    failures: list[Failure] = []
    failures_not_shown: int = 0


class Report(BaseModel):
    config_name: str
    run_id: str
    target_schema: str
    started_at: datetime
    finished_at: datetime
    passed: bool
    checks_passed: int
    checks_total: int
    checks: list[CheckResult]

    def failed(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed]
