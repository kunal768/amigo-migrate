"""`python -m amigo.checker`: check a target schema against the source, print JSON.

Uses read-only (amigo_reader) connections only.
"""

import argparse
import sys

from amigo import settings
from amigo.checker.config import load_config
from amigo.checker.run import connect_readonly, run_checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m amigo.checker", description=__doc__)
    parser.add_argument("--config", default="configs/demo.toml")
    parser.add_argument("--db", choices=["staging", "target"], default="staging")
    parser.add_argument("--schema", help="target schema to check (default: from config, usually app_next)")
    parser.add_argument("--run-id", required=True, help="run whose quarantined rows to compare")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    target_dsn = settings.staging_read_dsn() if args.db == "staging" else settings.target_read_dsn()
    with connect_readonly(settings.source_dsn()) as src, connect_readonly(target_dsn) as tgt:
        report = run_checks(cfg, src, tgt, args.run_id, args.schema)
    print(report.model_dump_json(indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
