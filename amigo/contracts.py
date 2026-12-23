"""Approved contracts: a run uses only a checker config and task that a person approved, byte for byte.

An approval records the SHA-256 of `configs/<name>.toml`, of the task file, and of the target DDL files the
config names, with who approved and when. A run refuses a contract whose files no longer match the latest
approval of that config, and a resumed run checks its snapshot against the approval it started from.

For an empty target the DDL files don't exist when the contract is approved: the approval records the DDL
as pending, the DDL is then drafted from the approved contract, and a person approves it on its own
(`ddl_approvals`). A run needs both.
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


DDL_PENDING = "pending"  # approvals.ddl_sha256 when the contract was approved before its DDL existed


def ddl_paths(cfg: Config) -> list[Path]:
    d = cfg.target_ddl
    return [Path(d.schema_file), Path(d.indexes_file), Path(d.constraints_file)]


def ddl_sha256(cfg: Config) -> str:
    """The target DDL is part of the contract: what the engine builds the shadow schema from."""
    return sha256_bytes(b"".join(sha256_file(p).encode() for p in ddl_paths(cfg)))


def ddl_missing(cfg: Config) -> bool:
    """None of the three DDL files exists yet (an empty target: the DDL is drafted after the contract)."""
    exist = [p.is_file() for p in ddl_paths(cfg)]
    if any(exist) and not all(exist):
        missing = [p.name for p, e in zip(ddl_paths(cfg), exist, strict=True) if not e]
        raise NotApproved(f"the target DDL is incomplete: {', '.join(missing)} missing")
    return not any(exist)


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
        checker_config_sha256=checker_config_sha256(cfg.model_dump(mode="json")),
        ddl_sha256=DDL_PENDING if ddl_missing(cfg) else ddl_sha256(cfg),
        task_path=str(task_path), task_sha256=sha256_file(task_path), approved_by=approved_by,
        requested_by=requested_by, via=via, answers=answers or {})
    return store.get_approval(approval_id)


def record_ddl(store: Store, config_path: str | Path, approved_by: str, via: str,
               requested_by: str | None = None) -> dict:
    """Record the target DDL files the approved contract names, as they are now, as approved."""
    config_path = Path(config_path).resolve()
    approval = store.latest_approval(str(config_path))
    if approval is None:
        raise NotApproved(f"configs/{config_path.name} has not been approved: approve the contract first")
    cfg = load_config(config_path)
    if ddl_missing(cfg):
        raise NotApproved(f"the target DDL that configs/{config_path.name} names doesn't exist yet")
    ddl_id = store.add_ddl_approval(name=_name(config_path), config_path=str(config_path), approval_id=approval["id"],
                                    ddl_sha256=ddl_sha256(cfg), approved_by=approved_by,
                                    requested_by=requested_by, via=via)
    return store.get_ddl_approval(ddl_id)


def _ddl_again(name: str) -> str:
    return (f"draft it from the approved contract and approve it on its own (the Review screen, or "
            f"`amigo draft-ddl {name}` and `amigo contract approve {name} --ddl`)")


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
    if approval["ddl_sha256"] == DDL_PENDING:
        ddl = store.latest_ddl_approval(str(config_path))
        if ddl is None:
            raise NotApproved(f"the target DDL for {name} has not been approved: {_ddl_again(name)}")
        ddl_when = f"{ddl['approved_by']} approved it on {ddl['ts'][:16].replace('T', ' ')} UTC"
        if ddl_missing(cfg) or ddl_sha256(cfg) != ddl["ddl_sha256"]:
            raise NotApproved(f"the target DDL for {name} changed after {ddl_when}: {_ddl_again(name)}")
        approval = {**approval, "ddl_approval": ddl}
    elif ddl_missing(cfg) or ddl_sha256(cfg) != approval["ddl_sha256"]:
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
    # The engine reads the DDL files again (indexes and constraints at the final check): still the approved ones.
    started_with = contract.get("ddl_sha256")
    if started_with is not None:
        cfg = Config.model_validate(checker_config)
        if ddl_missing(cfg) or ddl_sha256(cfg) != started_with:
            raise NotApproved("the target DDL changed after this run started; start a new run")


def snapshot_entry(approval: dict) -> dict:
    """What a run's snapshot keeps of its approval."""
    ddl = approval.get("ddl_approval")
    return {"approval_id": approval["id"], "name": approval["name"], "config_sha256": approval["config_sha256"],
            "task_sha256": approval["task_sha256"], "approved_by": approval["approved_by"], "approved_at": approval["ts"],
            "ddl_sha256": ddl["ddl_sha256"] if ddl else approval["ddl_sha256"],
            **({"ddl_approval_id": ddl["id"], "ddl_approved_by": ddl["approved_by"]} if ddl else {})}


def status(store: Store, config_path: str | Path, task_path: str | Path | None = None) -> dict:
    """For the catalog and the New run page: approved and matching, or why not."""
    try:
        approval, _ = require(store, config_path, task_path)
    except NotApproved as exc:
        return {"approved": False, "problem": str(exc), **({"ddl_pending": True} if ddl_pending(store, config_path) else {})}
    except (ValueError, OSError) as exc:
        return {"approved": False, "problem": str(exc)[:300]}
    ddl = approval.get("ddl_approval")
    return {"approved": True, "approved_by": approval["approved_by"], "approved_at": approval["ts"],
            "task": Path(approval["task_path"]).name.removesuffix(".md"),
            **({"ddl_approved_by": ddl["approved_by"], "ddl_approved_at": ddl["ts"]} if ddl else {})}


def ddl_pending(store: Store, config_path: str | Path) -> bool:
    """The contract was approved before its target DDL existed, and that DDL has no matching approval yet."""
    config_path = Path(config_path).resolve()
    approval = store.latest_approval(str(config_path))
    if approval is None or approval["ddl_sha256"] != DDL_PENDING:
        return False
    ddl = store.latest_ddl_approval(str(config_path))
    try:
        cfg = load_config(config_path)
        return ddl is None or ddl_missing(cfg) or ddl_sha256(cfg) != ddl["ddl_sha256"]
    except (NotApproved, ValueError, OSError):
        return True
