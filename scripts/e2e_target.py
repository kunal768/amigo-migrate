"""Empty or restore the development target for the browser test of a first migration
(frontend/e2e/empty-target.spec.ts). Development databases only: it drops schemas.

    uv run python scripts/e2e_target.py empty
    uv run python scripts/e2e_target.py reset
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def main() -> int:
    from amigo.checker.config import load_config
    from amigo.engine.dev import empty_target, reset_target

    if len(sys.argv) != 2 or sys.argv[1] not in ("empty", "reset"):
        print("usage: e2e_target.py empty|reset", file=sys.stderr)
        return 2
    cfg = load_config(REPO / "configs" / "demo.toml")
    (empty_target if sys.argv[1] == "empty" else reset_target)(cfg)
    print(f"target {sys.argv[1]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
