"""Approved contracts: a run uses only a checker config and task that a person approved, byte for byte.

An approval records the SHA-256 of `configs/<name>.toml`, of the task file, and of the target DDL files the
config names, with who approved and when. A run refuses a contract whose files no longer match the latest
approval of that config, and a resumed run checks its snapshot against the approval it started from.
"""

import hashlib
import json
from pathlib import Path

from amigo.checker.config import Config, load_config
from amigo.orchestrator.store import Store


class NotApproved(RuntimeError):
    """The contract has no approval, or changed after it was approved."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def checker_config_sha256(checker_config: dict) -> str:
    """Of the parsed config as a run's snapshot holds it (Config.model_dump(mode="json"))."""
    return sha256_bytes(json.dumps(checker_config, sort_keys=True, separators=(",", ":")).encode())


def ddl_sha256(cfg: Config) -> str:
    """The target DDL is part of the contract: what the engine builds the shadow schema from."""
    d = cfg.target_ddl
    return sha256_bytes(b"".join(sha256_file(p).encode() for p in (d.schema_file, d.indexes_file, d.constraints_file)))


def _name(config_path: Path) -> str:
    return config_path.name.removesuffix(".toml")


def record(store: Store, config_path: str | Path, task_path: str | Path, approved_by: str, via: str,
           requested_by: str | None = None, answers: dict | None = None) -> dict:
    """Record the files as they are now as approved. The config must load."""
    config_path, task_path = Path(config_path).resolve(), Path(task_path).resolve()
    data = config_path.read_bytes()
    cfg = load_config(config_path)
    if sha256_bytes(config_path.read_bytes()) != sha256_bytes(data):
        raise NotApproved(f"{config_path.name} changed while it was being approved; approve it again")
    approval_id = store.add_approval(
        name=_name(config_path), config_path=str(config_path), config_sha256=sha256_bytes(data),
        checker_config_sha256=checker_config_sha256(cfg.model_dump(mode="json")), ddl_sha256=ddl_sha256(cfg),
        task_path=str(task_path), task_sha256=sha256_file(task_path), approved_by=approved_by,
        requested_by=requested_by, via=via, answers=answers or {})
    return store.get_approval(approval_id)


def _again(name: str) -> str:
    return f"a person with the approver role approves it on the Review screen, or with `amigo contract approve {name}`"


def require(store: Store, config_path: str | Path, task_path: str | Path | None) -> tuple[dict, Config]:
    """The latest approval of this config, if the config, its target DDL and the task still match it.
    Returns the approval and the config loaded from the approved bytes' file. Raises NotApproved."""
    config_path = Path(config_path).resolve()
    name = _name(config_path)
    approval = store.latest_approval(str(config_path))
    if approval is None:
        raise NotApproved(f"configs/{config_path.name} has not been approved: {_again(name)}")
    when = f"{approval['approved_by']} approved it on {approval['ts'][:16].replace('T', ' ')} UTC"
    if sha256_file(config_path) != approval["config_sha256"]:
        raise NotApproved(f"configs/{config_path.name} changed after {when}: {_again(name)}")
    cfg = load_config(config_path)
    if checker_config_sha256(cfg.model_dump(mode="json")) != approval["checker_config_sha256"]:
        raise NotApproved(f"configs/{config_path.name} changed after {when}: {_again(name)}")
    if ddl_sha256(cfg) != approval["ddl_sha256"]:
        raise NotApproved(f"the target DDL that configs/{config_path.name} names changed after {when}: {_again(name)}")
    if task_path is not None:
        task_path = Path(task_path).resolve()
        if str(task_path) != approval["task_path"]:
            raise NotApproved(f"{name} was approved with the task tasks/{Path(approval['task_path']).name}, "
                              f"not tasks/{task_path.name}")
        if sha256_file(task_path) != approval["task_sha256"]:
            raise NotApproved(f"tasks/{task_path.name} changed after {when}: {_again(name)}")
    return approval, cfg


def require_snapshot(store: Store, contract: dict | None, checker_config: dict, task: str) -> None:
    """On resume: the run's snapshot is still the contract it was approved as."""
    if not contract:
        raise NotApproved("this run has no approved contract (started before contracts were approved, or an "
                          "evaluation run); start a new run")
    approval = store.get_approval(contract["approval_id"])
    if (approval is None or approval["checker_config_sha256"] != checker_config_sha256(checker_config)
            or approval["task_sha256"] != sha256_bytes(task.encode())):
        raise NotApproved("this run's checker config or task doesn't match the approval it started from")


def snapshot_entry(approval: dict) -> dict:
    """What a run's snapshot keeps of its approval."""
    return {"approval_id": approval["id"], "name": approval["name"], "config_sha256": approval["config_sha256"],
            "task_sha256": approval["task_sha256"], "approved_by": approval["approved_by"], "approved_at": approval["ts"]}


def status(store: Store, config_path: str | Path, task_path: str | Path | None = None) -> dict:
    """For the catalog and the New run page: approved and matching, or why not."""
    try:
        approval, _ = require(store, config_path, task_path)
    except NotApproved as exc:
        return {"approved": False, "problem": str(exc)}
    except (ValueError, OSError) as exc:
        return {"approved": False, "problem": str(exc)[:300]}
    return {"approved": True, "approved_by": approval["approved_by"], "approved_at": approval["ts"],
            "task": Path(approval["task_path"]).name.removesuffix(".md")}
