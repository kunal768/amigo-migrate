"""Reviewing and approving a drafted target DDL (an empty target), apart from the contract.

A DDL draft lives in ddl/<name>.draft/ (schema.sql, indexes.sql, constraints.sql) until a person approves
it; approval writes the files where the approved contract's `target_ddl` names them and records their
hash (contracts.record_ddl). Every save and approval passes the drafter's static check and the database
check: built in a rolled-back scratch schema by amigo/engine/ddl.py, then compared with the contract.

Shared by the API and the CLI. The caller checks roles and the two-person rule, and audits.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from amigo import contracts, drafts
from amigo.checker.config import Config, load_config
from amigo.drafter.ddl import NAMES, contract_tables, static_errors
from amigo.drafts import NAME
from amigo.orchestrator.store import Store
from amigo.review import ReviewError

MAX_FILE_CHARS = 200_000
Check = Callable[[list[dict]], Callable[[dict[str, str]], list[str]]]


class NoContract(LookupError):
    pass


def approved_contract(configs_dir: Path, store: Store, name: str) -> tuple[Path, Config, dict]:
    """The approved contract a DDL is drafted for: (config path, config, its approval)."""
    if not NAME.match(name):
        raise ReviewError(f"invalid name {name!r}")
    path = (configs_dir / f"{name}.toml").resolve()
    approval = store.latest_approval(str(path))
    if approval is None or not path.is_file():
        raise NoContract(f"configs/{name}.toml has not been approved: approve the contract first")
    status = contracts.status(store, path, None)
    if not status["approved"] and not contracts.ddl_pending(store, path):
        raise NoContract(status["problem"])
    return path, load_config(path), approval


def load(configs_dir: Path, store: Store, name: str) -> dict:
    """The DDL draft for the Review screen, with the contract's tables it must create."""
    _, cfg, approval = approved_contract(configs_dir, store, name)
    paths = drafts.ddl_draft_paths(configs_dir.parent, name)
    if not all(p.is_file() for p in paths.values()):
        raise FileNotFoundError(2, "no DDL draft", str(paths["schema_file"].parent))
    request = store.ddl_request(name) or {}
    notes = request.get("notes") or {}
    approved = {k: Path(p).read_text() for k, p in _targets(cfg).items()} if not contracts.ddl_missing(cfg) else None
    return {
        "name": name, "files": {k: p.read_text() for k, p in paths.items()}, "approved": approved,
        "tables": [{"name": t["name"], "key": t["key"], "columns": [c for c, _ in t["columns"]]}
                   for t in contract_tables(cfg)],
        "reasons": notes.get("reasons", {}), "open_questions": notes.get("open_questions", []),
        "contract": {"approved_by": approval["approved_by"], "approved_at": approval["ts"],
                     "target_ddl": {k: _shown(Path(p), configs_dir.parent) for k, p in _targets(cfg).items()}},
        "request": {k: v for k, v in request.items() if k not in ("drafted", "notes")} or None,
    }


def check(cfg: Config, files: dict[str, str], db_check: Check = drafts.ddl_check) -> list[str]:
    """Everything wrong with these files for this contract: the static check, then the database check."""
    errors = []
    for key in NAMES:
        text = files.get(key, "")
        if not isinstance(text, str) or len(text) > MAX_FILE_CHARS:
            errors.append(f"{NAMES[key]}: must be text of at most {MAX_FILE_CHARS:,} characters")
    if errors:
        return errors
    if not files.get("schema_file", "").strip():
        return ["schema.sql: empty; it creates the tables"]
    for key in NAMES:
        errors += static_errors(key, files[key])
    return errors or db_check(contract_tables(cfg))(files)


def save(configs_dir: Path, store: Store, name: str, files: dict[str, str], db_check: Check = drafts.ddl_check) -> None:
    _, cfg, _ = approved_contract(configs_dir, store, name)
    paths = drafts.ddl_draft_paths(configs_dir.parent, name)
    if not paths["schema_file"].is_file():
        raise FileNotFoundError(2, "no DDL draft", str(paths["schema_file"].parent))
    if errors := check(cfg, files, db_check):
        raise ReviewError("the DDL doesn't pass its checks", errors)
    for key, path in paths.items():
        path.write_text(_text(files[key]))


def approve(configs_dir: Path, store: Store, name: str, files: dict[str, str], approved_by: str,
            db_check: Check = drafts.ddl_check) -> dict:
    """Write the approved DDL where the contract names it, record its hash, remove the draft. Returns the
    approval and which files the reviewers changed from what the model drafted."""
    config_path, cfg, _ = approved_contract(configs_dir, store, name)
    draft_paths = drafts.ddl_draft_paths(configs_dir.parent, name)
    if not draft_paths["schema_file"].is_file():
        raise FileNotFoundError(2, "no DDL draft", str(draft_paths["schema_file"].parent))
    if errors := check(cfg, files, db_check):
        raise ReviewError("the DDL doesn't pass its checks", errors)
    request = store.ddl_request(name) or {}
    when = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    header = (f"-- Approved by {approved_by} on {when}"
              + (f", drafted for {request['requested_by']} by {request['endpoint']}" if request else "")
              + f".\n-- The target DDL of configs/{name}.toml. A run uses it only while its SHA-256 matches the "
              "approval record (amigo contract status).\n")
    for key, path in _targets(cfg).items():
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(header + _text(files[key]))
    approval = contracts.record_ddl(store, config_path, approved_by, via="review",
                                    requested_by=request.get("requested_by"))
    drafted = request.get("drafted") or {}
    changed = sorted(NAMES[k] for k in NAMES if drafted and _text(drafted.get(k, "")) != _text(files[k]))
    discard(configs_dir, store, name)
    return {"approval": approval, "edited_files": changed}


def discard(configs_dir: Path, store: Store, name: str) -> None:
    if not NAME.match(name):
        raise ReviewError(f"invalid name {name!r}")
    folder = drafts.ddl_draft_paths(configs_dir.parent, name)["schema_file"].parent
    if folder.is_dir():
        shutil.rmtree(folder)
    store.delete_ddl_request(name)


def list_pending(configs_dir: Path, store: Store) -> list[dict]:
    """Approved contracts whose target DDL is still to be drafted or approved, and whether a draft waits."""
    out = []
    for path in sorted(configs_dir.glob("*.toml")):
        name = path.name.removesuffix(".toml")
        if not NAME.match(name) or not contracts.ddl_pending(store, path):
            continue
        request = store.ddl_request(name) or {}
        waiting = drafts.ddl_draft_paths(configs_dir.parent, name)["schema_file"].is_file()
        out.append({"name": name, "draft": waiting, "requested_by": request.get("requested_by") if waiting else None,
                    "requested_at": request.get("ts") if waiting else None})
    return out


def _targets(cfg: Config) -> dict[str, Path]:
    d = cfg.target_ddl
    return {"schema_file": Path(d.schema_file), "indexes_file": Path(d.indexes_file),
            "constraints_file": Path(d.constraints_file)}


def _shown(path: Path, root: Path) -> str:
    return str(path.relative_to(root.resolve())) if path.is_relative_to(root.resolve()) else str(path)


def _text(sql: str) -> str:
    return sql.strip() + "\n" if sql.strip() else ""
