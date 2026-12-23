"""Approve a contract in a test's state database, as an approver would (amigo contract approve)."""

from pathlib import Path

from amigo import contracts
from amigo.orchestrator.store import Store

REPO = Path(__file__).resolve().parent.parent


def approve(store: Store | Path | str, config: str | Path = "configs/demo.toml", task: str | Path = "tasks/demo.md",
            by: str = "april") -> dict:
    store = store if isinstance(store, Store) else Store(store)
    config, task = Path(config), Path(task)
    return contracts.record(store, config if config.is_absolute() else REPO / config,
                            task if task.is_absolute() else REPO / task, by, via="cli")
