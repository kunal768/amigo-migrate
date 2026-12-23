"""Around the drafter (amigo/drafter/), which does no I/O of its own: gather its inputs from the read-only
logins, and write what it returns as configs/<name>.draft.toml and tasks/<name>.draft.md.

Shared by `amigo draft` and POST /api/drafts.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from amigo import profile as profiler
from amigo.drafter import Draft, DraftInputs, config_toml

NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
DDL_FILES = {"schema_file": "schema.sql", "indexes_file": "indexes.sql", "constraints_file": "constraints.sql"}


class DraftRefused(RuntimeError):
    pass


def gather(goal: str, source: profiler.ProfileSource, live_schema: str, target_ddl: dict[str, Path],
           tagged: set[tuple[str, str]], top_values: bool,
           planned: dict[str, Path] | None = None) -> DraftInputs:
    """Schemas from the catalog (amigo_reader), a fresh profile, and the tags that already exist. When the
    target has no tables yet and `planned` is given, the contract names those DDL files: they are drafted
    from the contract once it is approved (planned_ddl)."""
    source_schema, prof = _source(source, tagged, top_values)
    target_schema = _target_schema(live_schema)
    if target_schema is None and planned is not None:
        target_ddl = planned
    return DraftInputs(goal=goal, source_schema=source_schema, profile=prof, target_ddl=target_ddl,
                       target_schema=target_schema, live_schema=live_schema,
                       source_kind=source.kind, source_database=source.database, tagged=set(tagged))


def _source(source: profiler.ProfileSource, tagged: set[tuple[str, str]], top_values: bool) -> tuple[dict, dict]:
    """The source's catalog (or, for MongoDB, its field paths and types) and a fresh profile."""
    if source.kind == "postgres" and len(source.schemas) != 1:
        raise DraftRefused("a draft reads one source schema; name one with --schema")
    prof = profiler.build_profile(source, top_values=top_values, hide=tagged)
    if source.kind == "mongodb":
        source_schema = {"schema": f"mongodb:{source.database}", "documents": {
            t["name"]: {path: sorted(f["types"]) for path, f in t["fields"].items()} for t in prof["tables"]}}
    else:
        from amigo.engine.connections import connect_source
        from amigo.orchestrator.schema import read_schema

        with connect_source() as conn:
            source_schema = read_schema(conn, source.schemas[0])
    return source_schema, prof


def target_is_empty(live_schema: str) -> bool:
    """The target has no tables in the live schema (or no live schema): a first migration."""
    return _target_schema(live_schema) is None


def _target_schema(live_schema: str) -> dict | None:
    from amigo.engine.connections import connect_reader
    from amigo.orchestrator.schema import read_schema

    with connect_reader("target") as conn:
        if conn.execute("SELECT to_regnamespace(%s)", (live_schema,)).fetchone()[0] is None:
            return None
        schema = read_schema(conn, live_schema, present_as=f"{live_schema}_next")
    return schema if schema["tables"] else None


# ------------------------------------------------------------------ the target DDL, for an empty target


def planned_ddl(project_root: Path, name: str) -> dict[str, Path]:
    """Where an empty target's DDL will be, once drafted and approved: ddl/<name>/."""
    return {key: Path(project_root) / "ddl" / name / file for key, file in DDL_FILES.items()}


def ddl_draft_paths(project_root: Path, name: str) -> dict[str, Path]:
    """A DDL draft waiting for review: ddl/<name>.draft/."""
    return {key: Path(project_root) / "ddl" / f"{name}.draft" / file for key, file in DDL_FILES.items()}


def ddl_inputs(cfg, task: str, answers: dict, note: str, source: profiler.ProfileSource,
               tagged: set[tuple[str, str]], top_values: bool):
    """The DDL drafter's inputs: the approved contract's tables by name, the task, the source catalog and
    a fresh profile (both read-only)."""
    from amigo.drafter.ddl import DdlInputs, contract_tables

    source_schema, prof = _source(source, tagged, top_values)
    return DdlInputs(note=note, task=task, answers=answers, tables=contract_tables(cfg), source_schema=source_schema,
                     profile=prof, live_schema=cfg.live_schema, tagged=set(tagged))


def ddl_check(tables: list[dict]):
    """The drafter's database check: build the files in a rolled-back scratch schema on staging (the engine
    does it, with the staging write login) and compare what they create with the contract."""
    import tempfile

    from amigo.engine.ddl import DDLError, in_scratch_schema
    from amigo.orchestrator.schema import read_schema

    def check(files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="amigo-ddl-") as folder:
            paths = {key: Path(folder) / DDL_FILES[key] for key in DDL_FILES}
            for key, path in paths.items():
                path.write_text(files.get(key, ""))
            try:
                built = in_scratch_schema(paths, read_schema)
            except DDLError as exc:
                return [str(exc)[:300]]
        return compare_ddl(tables, built)

    return check


def compare_ddl(tables: list[dict], built: dict) -> list[str]:
    """What the built schema lacks for the contract: tables, primary keys on the key, and every column."""
    errors = []
    created = built.get("tables", {})
    for t in tables:
        if t["name"] not in created:
            errors.append(f"table {t['name']}: not created")
            continue
        have = {c["name"] for c in created[t["name"]]["columns"]}
        if missing := [c for c, _ in t["columns"] if c not in have]:
            errors.append(f"table {t['name']}: no column {', '.join(missing)}")
        if f"PRIMARY KEY ({t['key']})" not in created[t["name"]]["constraints"]:
            errors.append(f"table {t['name']}: the primary key must be ({t['key']})")
    if extra := sorted(set(created) - {t["name"] for t in tables}):
        errors.append(f"creates {', '.join(extra)}, which the contract doesn't load")
    return errors


def write_ddl_draft(files: dict[str, str], project_root: Path, name: str, force: bool = False) -> dict[str, Path]:
    if not NAME.match(name):
        raise DraftRefused(f"invalid name {name!r}: lower-case letters, digits and _")
    paths = ddl_draft_paths(project_root, name)
    if any(p.exists() for p in paths.values()) and not force:
        raise DraftRefused(f"a DDL draft for {name} already exists in ddl/{name}.draft/; replace it with force")
    next(iter(paths.values())).parent.mkdir(parents=True, exist_ok=True)
    for key, path in paths.items():
        path.write_text(files.get(key, ""))
    return paths


def ddl_from_folder(folder: Path) -> dict[str, Path]:
    folder = Path(folder).resolve()
    paths = {key: folder / name for key, name in DDL_FILES.items()}
    missing = [p.name for p in paths.values() if not p.is_file()]
    if missing:
        raise DraftRefused(f"{folder} has no {', '.join(missing)}: --target-ddl names a folder with "
                           "schema.sql, indexes.sql and constraints.sql")
    return paths


def relative_ddl(paths: dict[str, Path], configs_dir: Path) -> dict[str, Path]:
    """target_ddl as the config file will hold it: relative to configs/ when the file is in the project,
    else absolute."""
    root = configs_dir.resolve().parent
    out = {}
    for key, value in paths.items():
        path = Path(value).resolve()
        out[key] = Path(os.path.relpath(path, configs_dir.resolve())) if path.is_relative_to(root) else path
    return out


def write(result: Draft, name: str, configs_dir: Path, tasks_dir: Path, header: list[str],
          force: bool = False) -> tuple[Path, Path]:
    if not NAME.match(name):
        raise DraftRefused(f"invalid draft name {name!r}: lower-case letters, digits and _")
    config_path, task_path = configs_dir / f"{name}.draft.toml", tasks_dir / f"{name}.draft.md"
    existing = [str(p) for p in (config_path, task_path) if p.exists()]
    if existing and not force:
        raise DraftRefused(f"{' and '.join(existing)} already exist; pass --force to replace them")
    configs_dir.mkdir(parents=True, exist_ok=True)
    tasks_dir.mkdir(parents=True, exist_ok=True)
    config_path.write_text(config_toml(result, header))
    task_path.write_text(result.task)
    return config_path, task_path


def header(goal: str, endpoint, result: Draft) -> list[str]:
    u = result.usage
    lines = [f"Drafted by {endpoint.name} ({endpoint.model}, {endpoint.locality}) from the goal:",
             *(f"  {line}" for line in goal.strip().splitlines()),
             (f"{result.attempts} attempt(s), {u.get('input_tokens', 0)} input and {u.get('output_tokens', 0)} "
              f"output tokens, ${u.get('cost_usd', 0):.4f}."),
             "A draft: a person reviews and approves it before any run uses it. Every item has a `why`."]
    if result.forced_tags:
        lines.append("Tagged sensitive by Amigo (only an approver can remove these): " + ", ".join(result.forced_tags))
    return lines
