"""MigrationBench runner: the same as `amigo bench`, from a checkout (bench/README.md).

    uv run python bench/runner.py --model local-ollama --task chinook --track transform --runs 3

The code is in amigo/bench/ (amigo/bench/runner.py runs one model on one dataset and track).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amigo.cli import main

if __name__ == "__main__":
    sys.exit(main(["bench", *sys.argv[1:]]))
