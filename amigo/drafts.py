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
           tagged: set[tuple[str, str]], top_values: bool) -> DraftInputs:
    """Schemas from the catalog (amigo_reader), a fresh profile, and the tags that already exist."""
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
    return DraftInputs(goal=goal, source_schema=source_schema, profile=prof, target_ddl=target_ddl,
                       target_schema=_target_schema(live_schema), live_schema=live_schema,
                       source_kind=source.kind, source_database=source.database, tagged=set(tagged))


def _target_schema(live_schema: str) -> dict | None:
    from amigo.engine.connections import connect_reader
    from amigo.orchestrator.schema import read_schema

    with connect_reader("target") as conn:
        if conn.execute("SELECT to_regnamespace(%s)", (live_schema,)).fetchone()[0] is None:
            return None
        schema = read_schema(conn, live_schema, present_as=f"{live_schema}_next")
    return schema if schema["tables"] else None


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
