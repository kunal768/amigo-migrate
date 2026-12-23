"""Reviewing a draft: the files around it, edits, and approval (the Review screen and its API).

A draft is `configs/<name>.draft.toml` plus `tasks/<name>.draft.md`. A person edits it (saved back into the
draft files) and an approver approves it: that writes `configs/<name>.toml` and `tasks/<name>.md`, records
their hashes (amigo/contracts.py), and removes the draft. No model is involved here.
"""

import json
import os
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from amigo import contracts
from amigo.checker.config import load_config
from amigo.drafter import contract_toml
from amigo.drafts import NAME
from amigo.orchestrator.store import Store

# Fields of a contract a person may not change on the Review screen: where the data comes from and goes,
# set by Amigo when the draft was made.
FIXED = ("source", "target_ddl", "target_schema", "live_schema", "quarantine_table")
MAX_TASK_CHARS = 20_000
MAX_ANSWER_CHARS = 2_000


class ReviewError(ValueError):
    """The edit or approval can't be accepted; `errors` lists what to fix."""

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


@dataclass
class Paths:
    configs: Path
    tasks: Path

    def draft(self, name: str) -> tuple[Path, Path]:
        return self.configs / f"{name}.draft.toml", self.tasks / f"{name}.draft.md"

    def approved(self, name: str) -> tuple[Path, Path]:
        return self.configs / f"{name}.toml", self.tasks / f"{name}.md"


def _check_name(name: str) -> None:
    if not NAME.match(name):
        raise ReviewError(f"invalid draft name {name!r}")


def _read(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def drafted_contract(config_path: Path) -> dict:
    """The contract as the model drafted it, kept with the draft request: the audit log records what the
    people reviewing it changed."""
    data = _read(config_path)
    data.pop("open_questions", None)
    return data


def list_drafts(paths: Paths, store: Store) -> list[dict]:
    out = []
    for path in sorted(paths.configs.glob("*.draft.toml")):
        name = path.name.removesuffix(".draft.toml")
        if not NAME.match(name):
            continue
        try:
            data = _read(path)
        except (tomllib.TOMLDecodeError, OSError) as exc:
            out.append({"name": name, "error": str(exc)[:300]})
            continue
        request = store.draft_request(name) or {}
        out.append({"name": name, "title": data.get("name", name), "tables": len(data.get("tables", [])),
                    "open_questions": len(data.get("open_questions", [])),
                    "requested_by": request.get("requested_by"), "requested_at": request.get("ts"),
                    "goal": request.get("goal"), "endpoint": request.get("endpoint"),
                    "replaces": paths.approved(name)[0].is_file()})
    return out


def load(paths: Paths, store: Store, name: str) -> dict:
    """The draft, the approved contract it would replace (or None), and the tags only an approver may remove."""
    _check_name(name)
    config_path, task_path = paths.draft(name)
    if not config_path.is_file():
        raise FileNotFoundError(2, "no such draft", str(config_path))
    data = _read(config_path)
    questions, answers = data.pop("open_questions", []), data.pop("answers", {})
    approved_config, approved_task = paths.approved(name)
    approved = None
    if approved_config.is_file():
        approved = _read(approved_config)
        approved.pop("open_questions", None)
        approved.pop("answers", None)
    return {
        "name": name, "draft": data, "task": task_path.read_text() if task_path.is_file() else "",
        "open_questions": questions, "answers": answers,
        "approved": approved, "approved_task": approved_task.read_text() if approved_task.is_file() else None,
        "approval": contracts.status(store, approved_config, approved_task) if approved_config.is_file() else None,
        "request": {k: v for k, v in (store.draft_request(name) or {}).items() if k != "drafted"} or None,
        "protected_tags": sorted(f"{t}.{c}" for t, c in protected_tags(data, approved)),
    }


def tags(data: dict | None) -> set[tuple[str, str]]:
    return {(t.get("name"), c.get("name")) for t in (data or {}).get("tables", [])
            for c in t.get("columns", []) if c.get("sensitive")}


def protected_tags(draft: dict, approved: dict | None) -> set[tuple[str, str]]:
    """Sensitive tags in the draft or in the approved contract: removing one (untagging the column, or
    removing or renaming the column) needs an approver, and is audited."""
    return tags(draft) | tags(approved)


def merged(draft: dict, edited: dict) -> dict:
    """The person's edits, with the fields they may not change taken from the draft."""
    if not isinstance(edited, dict) or not isinstance(edited.get("tables"), list):
        raise ReviewError("the contract must be an object with a list of tables")
    out = {k: v for k, v in edited.items() if k not in FIXED and k not in ("open_questions", "answers")}
    for key in FIXED:
        if key in draft:
            out[key] = draft[key]
    return out


def validate(data: dict, configs_dir: Path):
    """Load the contract as the checker will: from a file next to the real one, so relative DDL paths resolve
    the same way. Returns the Config; raises ReviewError with one line per problem."""
    fd, tmp = tempfile.mkstemp(dir=configs_dir, prefix=".review-", suffix=".toml")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(contract_toml(data, []))
        return load_config(tmp)
    except ValueError as exc:
        errors = ([f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
                  if hasattr(exc, "errors") else [str(exc).splitlines()[0]])
        raise ReviewError("the contract doesn't validate", errors[:20]) from None
    finally:
        Path(tmp).unlink(missing_ok=True)


def _answers(questions: list[str], answers: object, required: bool) -> dict[str, str]:
    if not isinstance(answers, dict):
        raise ReviewError("answers must map each open question to an answer")
    clean = {q: str(answers.get(q, "")).strip()[:MAX_ANSWER_CHARS] for q in questions}
    missing = [q for q, a in clean.items() if not a]
    if required and missing:
        raise ReviewError("answer every open question before approving", [f"unanswered: {q}" for q in missing])
    return {q: a for q, a in clean.items() if a}


def removed_tags(current: dict, approved: dict | None, final: dict) -> list[str]:
    return sorted(f"{t}.{c}" for t, c in protected_tags(current, approved) - tags(final))


def save(paths: Paths, store: Store, name: str, edited: dict, task: str, answers: object,
         may_remove_tags: bool) -> dict:
    """Save edits into the draft files. Returns {"removed_tags": [...]} for the audit log."""
    review = load(paths, store, name)
    final = merged(review["draft"], edited)
    # Saving can only lose a tag the draft carries. A tag of the current contract that the draft lacks
    # stays protected: only approving (an approver, audited) can let it go.
    removed = sorted(f"{t}.{c}" for t, c in tags(review["draft"]) - tags(final))
    if removed and not may_remove_tags:
        raise PermissionError(f"only an approver can remove a sensitive tag: {', '.join(removed)}")
    if len(task) > MAX_TASK_CHARS:
        raise ReviewError(f"the task description is over {MAX_TASK_CHARS:,} characters")
    validate(final, paths.configs)
    clean = _answers(review["open_questions"], answers, required=False)
    config_path, task_path = paths.draft(name)
    header = [line[1:].strip() for line in config_path.read_text().splitlines()
              if line.startswith("#") and not line.startswith(("# open question:", "#   answer:"))]
    config_path.write_text(contract_toml(final, header, review["open_questions"], clean))
    task_path.write_text(task)
    return {"removed_tags": removed}


def approve(paths: Paths, store: Store, name: str, edited: dict, task: str, answers: object,
            approved_by: str) -> dict:
    """Write the approved contract, record its hashes, remove the draft. The caller checked the approver role
    and the two-person rule. Returns the approval and what changed, for the audit log."""
    review = load(paths, store, name)
    final = merged(review["draft"], edited)
    removed = removed_tags(review["draft"], review["approved"], final)
    if not task.strip():
        raise ReviewError("the task description is empty")
    if len(task) > MAX_TASK_CHARS:
        raise ReviewError(f"the task description is over {MAX_TASK_CHARS:,} characters")
    validate(final, paths.configs)
    clean = _answers(review["open_questions"], answers, required=True)
    request = review["request"] or {}
    drafted = (store.draft_request(name) or {}).get("drafted") or review["draft"]
    when = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    header = [f"Approved by {approved_by} on {when}" + (f", drafted for {request['requested_by']} by "
                                                          f"{request['endpoint']}" if request else "") + ".",
              *([f"Goal: {line}" for line in request["goal"].strip().splitlines()] if request else []),
              "A run uses this file only while its SHA-256 matches the approval record (amigo contract status)."]
    config_path, task_path = paths.approved(name)
    config_path.write_text(contract_toml(final, header, review["open_questions"] or None, clean or None))
    task_path.write_text(task)
    approval = contracts.record(store, config_path, task_path, approved_by, via="review",
                                requested_by=request.get("requested_by"), answers=clean)
    for path in paths.draft(name):
        path.unlink(missing_ok=True)
    store.delete_draft_request(name)
    return {"approval": approval, "removed_tags": removed, "changes": changes(drafted, final)}


def discard(paths: Paths, store: Store, name: str) -> None:
    _check_name(name)
    for path in paths.draft(name):
        path.unlink(missing_ok=True)
    store.delete_draft_request(name)


def _items(data: dict) -> dict[str, dict]:
    out = {}
    for t in data.get("tables", []):
        out[f"tables.{t.get('name')}"] = {k: v for k, v in t.items() if k not in ("columns", "quarantine", "why")}
        if t.get("quarantine"):
            out[f"tables.{t.get('name')}.quarantine"] = {k: v for k, v in t["quarantine"].items() if k != "why"}
        for c in t.get("columns", []):
            out[f"tables.{t.get('name')}.columns.{c.get('name')}"] = {k: v for k, v in c.items() if k != "why"}
    for inv in data.get("invariants", []):
        out[f"invariants.{inv.get('name')}"] = {k: v for k, v in inv.items() if k != "why"}
    return out


def changes(before: dict, after: dict) -> dict[str, list[str]]:
    """Items the person removed, added or edited relative to the draft: for the audit log."""
    a, b = _items(before), _items(after)
    return {"removed": sorted(set(a) - set(b)), "added": sorted(set(b) - set(a)),
            "edited": sorted(k for k in set(a) & set(b) if json.dumps(a[k], sort_keys=True) != json.dumps(b[k], sort_keys=True))}
