"""Check a MigrationBench dataset's hidden reference contract with its hand-written transforms.

Loads the dataset's reference transforms (bench/reference/<dataset>/transforms/<table>.sql) through the
real chunk engine, full mode, into staging; runs FINAL_CHECK (indexes, foreign keys, every checker
check); prints a JSON summary with the checks and timings; then rejects the load (a failed load holds nothing), which drops its
shadow schema, so the next check can start. Exit 0 only if every check passed.

    uv run python bench/check_reference.py pagila [chinook pagila-mongo demo-planted ...]

The dataset must be loaded first: bench/datasets/<dataset>/load.sh.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
DATASETS = ("demo-planted", "pagila", "chinook", "pagila-mongo")


def transforms(dataset: str, tables: list[str]) -> dict[str, str]:
    folder = BENCH / "reference" / dataset / "transforms"
    return {t: (folder / f"{t}.sql").read_text() for t in tables}


def check(dataset: str, db: str = "staging", workers: int = 4, keep: bool = False) -> dict:
    from amigo.checker.config import load_config
    from amigo.cutover import reject
    from amigo.engine.runner import finalize, load

    config = BENCH / "reference" / dataset / "config.toml"
    cfg = load_config(config)
    started = time.monotonic()
    summary = load(config, transforms(dataset, [t.name for t in cfg.tables]), db=db, mode="full", workers=workers)
    loaded = time.monotonic()
    report = finalize(summary.run_id, db=db) if summary.status == "loaded" else None
    checked = time.monotonic()
    if report is not None and not keep:  # free the shadow schema for the next check (a failed run doesn't hold it)
        reject(summary.run_id, db=db)
    return {
        "dataset": dataset, "run_id": summary.run_id, "load_status": summary.status, "chunks": summary.chunks,
        "passed": bool(report and report.passed),
        "checks_passed": report.checks_passed if report else 0, "checks_total": report.checks_total if report else 0,
        "failed": [c.name for c in report.failed()] if report else [p.table for p in summary.problems],
        "load_seconds": round(loaded - started, 1), "final_check_seconds": round(checked - loaded, 1),
        "checks": [{"name": c.name, "kind": c.kind, "passed": c.passed, "source": c.source_value,
                    "target": c.target_value} for c in report.checks] if report else [],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("datasets", nargs="+", choices=DATASETS)
    ap.add_argument("--db", default="staging", choices=["staging", "target"])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--keep", action="store_true", help="leave the run loaded, verified or failed")
    args = ap.parse_args()
    results = [check(d, args.db, args.workers, args.keep) for d in args.datasets]
    print(json.dumps(results, indent=2, default=str))
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
