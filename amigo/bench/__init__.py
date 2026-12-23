"""MigrationBench: how well a model migrates a database, graded by the checker against a hidden reference.

Two tracks, on the datasets in bench/datasets/ (each with a hidden reference contract in
bench/reference/<dataset>/):

- transform: the reference contract is given (the checker uses it; the model sees only the schemas and
  the dataset's task.md), the model writes the transforms;
- e2e: the model drafts the contract from the goal (the dataset's task.md), then a separate transform
  run writes the transforms for the drafted contract.

Either way a run passes when its transforms, loaded in full into staging, pass every check of the
hidden reference contract. The e2e track also compares the draft with the reference (amigo.bench.compare).
Every model gets the same prompts, tools, attempt budget, token budget and sampling settings; each run
writes one result file (FORMAT) with the dataset's fingerprint, the Amigo version, the model, the
endpoint kind, the date and the seed.
"""

from __future__ import annotations

import hashlib
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

from amigo.bench.datasets import SOURCES

FORMAT = "migrationbench/1"
TRACKS = ("transform", "e2e")
# The same for every model (fairness): attempts per transform run, sampling, and the per-run budgets.
MAX_ATTEMPTS = 3
TEMPERATURE = 0.2
BUDGETS = {"max_tokens": 400_000, "max_cost_usd": 2.0, "max_wall_seconds": 3600.0, "context_fraction": 0.9}
DRAFT_MAX_COST_USD = 1.0


@dataclass(frozen=True)
class Dataset:
    name: str
    bench: Path  # the bench/ folder

    @property
    def folder(self) -> Path:
        return self.bench / "datasets" / self.name

    @property
    def reference(self) -> Path:
        return self.bench / "reference" / self.name / "config.toml"

    @property
    def task(self) -> Path:
        return self.folder / "task.md"

    @property
    def ddl(self) -> Path:
        return self.folder / "ddl"

    @property
    def source(self) -> tuple[str, str]:
        return SOURCES[self.name]

    def live_schema(self) -> str:
        return tomllib.loads(self.reference.read_text()).get("live_schema", "app")

    def files(self) -> list[Path]:
        """Every file that defines the dataset and its answer key: results with the same fingerprint are
        comparable."""
        found = [p for p in self.folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        found += [p for p in (self.bench / "reference" / self.name).rglob("*") if p.is_file()]
        return sorted(found)

    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for p in self.files():
            h.update(str(p.relative_to(self.bench)).encode() + b"\0" + p.read_bytes() + b"\0")
        return h.hexdigest()


def load_datasets(bench: Path) -> dict[str, Dataset]:
    """The datasets that have a task, a target DDL and a reference contract."""
    out = {}
    for name in SOURCES:
        d = Dataset(name, Path(bench))
        if d.task.is_file() and d.reference.is_file() and d.ddl.is_dir():
            out[name] = d
    return out


def pass_at_k(n: int, c: int, k: int) -> float | None:
    """The chance that at least one of k runs drawn from n (c of them passing) passes: the unbiased
    estimator 1 - C(n-c, k) / C(n, k). None when there are fewer than k runs."""
    if n < k or k < 1:
        return None
    if n - c < k:
        return 1.0
    return round(1.0 - math.comb(n - c, k) / math.comb(n, k), 4)


# What went wrong, in the checker's terms: a failed check's name ends in its kind.
CHECK_KINDS = {"row_count": "row_count", "content_hash": "hash", "quarantine": "quarantine"}


def check_kind(check: str) -> str:
    """customers.row_count -> row_count; invariant.x -> invariant; constraint.x -> constraint;
    a bare name (sql_error) stays as it is."""
    head, dot, tail = check.partition(".")
    if not dot:  # no transform reached the checker: sql_error, missing_table, engine_error
        return check
    if head in ("invariant", "constraint", "index"):
        return head
    return CHECK_KINDS.get(tail, "other")


def failure_kinds(failed_checks: list[str], failure: str | None) -> list[str]:
    """The kinds of one run's failure: the checks it failed, or why no transform reached the checker
    (refused by the policy, malformed answers, an SQL error, the budget, the draft)."""
    kinds = {check_kind(c) for c in failed_checks}
    if failure and not kinds:
        kinds.add(failure)
    return sorted(kinds)


def summarize(runs: list[dict]) -> dict:
    """pass@1 and pass@3, attempts, tokens, cost, wall time and failure kinds over one model's runs."""
    # Unavailable (the endpoint never answered usefully) and not run (the drafting prompt doesn't fit the
    # endpoint's context window) count for neither side.
    counted = [r for r in runs if r["outcome"] not in ("unavailable", "not_run")]
    passed = [r for r in counted if r["outcome"] == "passed"]
    kinds: dict[str, int] = {}
    for r in counted:
        for k in r["failure_kinds"]:
            kinds[k] = kinds.get(k, 0) + 1
    n, c = len(counted), len(passed)
    return {
        "runs": len(runs), "counted": n, "passed": c,
        "pass_at_1": pass_at_k(n, c, 1), "pass_at_3": pass_at_k(n, c, 3),
        "mean_attempts": round(sum(r["attempts"] for r in counted) / n, 2) if n else None,
        "tokens": {"input": sum(r["tokens"]["input"] for r in runs), "output": sum(r["tokens"]["output"] for r in runs)},
        "cost_usd": round(sum(r["cost_usd"] for r in runs), 6),
        "wall_seconds": round(sum(r["wall_seconds"] for r in runs), 1),
        "failure_kinds": dict(sorted(kinds.items())),
        "unavailable": sum(r["outcome"] == "unavailable" for r in runs),
        "not_run": sum(r["outcome"] == "not_run" for r in runs),
    }


# Typical tokens of one run, from the first runs on these datasets, for the cost estimate shown before a
# priced endpoint runs (each run is still held to BUDGETS): a transform run's attempts, and a draft.
TYPICAL = {"transform": (25_000, 4_000), "e2e": (25_000 + 18_000, 4_000 + 13_000)}


def estimate_cost(endpoint, tracks: list[str], runs: int) -> tuple[float, float]:
    """(expected, at most) in USD for these dataset/track pairs, `runs` each."""
    p = endpoint.prices
    expected = sum(runs * (TYPICAL[t][0] * p.input + TYPICAL[t][1] * p.output) / 1_000_000 for t in tracks)
    at_most = sum(runs * (BUDGETS["max_cost_usd"] + (DRAFT_MAX_COST_USD if t == "e2e" else 0)) for t in tracks)
    return round(expected, 4), round(at_most, 2)
