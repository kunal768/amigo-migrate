"""Source profiler: what a source holds, measured, with no model.

    profile = build_profile(ProfileSource("postgres", schemas=["pagila"]))
    path = save(profile)          # <project>/profiles/postgres-pagila.json

Reads only through the read-only source logins (amigo_reader for Postgres, SOURCE_MONGODB_URI for
MongoDB), never landing tables. Per table or collection: row count, NULL rate and distinct count per
column (estimates on large tables, which are sampled; the profile says so), min and max for numbers and
dates, length range and counts of empty, padded, number-like and not-lowercase values for text, key
candidates, catalog foreign keys, likely foreign keys (name match plus value overlap), MongoDB field
paths with type counts, and suggested invariants.

No raw values by default. With the admin setting `profile_top_values` on, low-cardinality columns get
their top values, never for tagged columns or columns whose names look personal; the profile then says
`raw_values: true`, and amigo/orchestrator/feedback.py lets it reach only internal endpoints.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_VERSION = 1
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,99}$")
# Column names that never get top values, tagged or not.
PERSONAL = re.compile(r"(e_?mail|phone|fax|mobile|password|passwd|pwd|secret|token|ssn|social|passport|"
                      r"card|iban|account|birth|dob|salary|address|street|postal|zip|name|ip_?addr|"
                      r"latitude|longitude|picture|photo)", re.IGNORECASE)


class ProfileError(RuntimeError):
    pass


@dataclass
class ProfileSource:
    kind: str                                   # "postgres" or "mongodb"
    schemas: list[str] = field(default_factory=list)  # postgres
    database: str | None = None                 # mongodb

    @property
    def name(self) -> str:
        return f"{self.kind}-{'+'.join(self.schemas) if self.kind == 'postgres' else self.database}".lower()


def source_from_config(cfg) -> ProfileSource:
    if cfg.source.kind == "mongodb":
        return ProfileSource("mongodb", database=cfg.source.database)
    return ProfileSource("postgres", schemas=cfg.source_schemas)


def hidden_columns(cfg) -> set[tuple[str, str]]:
    """(table or collection, source column or path) of every column the config tags sensitive."""
    hide = set()
    for t in cfg.tables if cfg else []:
        for c in t.columns:
            if not c.sensitive:
                continue
            if cfg.source.kind == "mongodb":
                hide.add((t.source_table, c.source.replace(f"{t.rows}.", f"{t.rows}[].") if t.rows else c.source))
            else:
                hide.update((t.source_table, m) for m in re.findall(r"\bs\.(\w+)", c.source))
    return hide


def build_profile(source: ProfileSource, top_values: bool = False, hide: set[tuple[str, str]] = frozenset()) -> dict:
    """Profile the source. `top_values` comes from the admin setting; `hide` from the config's tags."""
    started = time.monotonic()
    hide = set(hide)

    def allowed(table: str, column: str) -> bool:
        """May this column get top values? Never a tagged one, never one whose name looks personal."""
        return (table, column) not in hide and not PERSONAL.search(column.rsplit(".", 1)[-1])
    if source.kind == "postgres":
        if not source.schemas:
            raise ProfileError("no schema to profile: name one with --schema")
        from amigo.engine.connections import connect_source
        from amigo.profile import postgres, suggest

        with connect_source() as conn:
            tables = postgres.profile_schemas(conn, source.schemas, top_values, allowed)
            postgres.orphan_counts(conn, tables)
            likely = postgres.likely_foreign_keys(conn, tables)
        invariants = suggest.postgres_invariants(tables, likely)
        described = {"kind": "postgres", "schemas": source.schemas}
    elif source.kind == "mongodb":
        if not source.database:
            raise ProfileError("no database to profile: name one with --mongodb")
        from amigo.connectors.mongodb import MongoSource
        from amigo.profile import mongodb, suggest

        src = MongoSource.connect(source.database)
        try:
            tables = mongodb.profile_database(src.db, top_values, allowed)
        finally:
            src.close()
        likely, invariants = [], suggest.mongodb_invariants(tables)
        described = {"kind": "mongodb", "database": source.database}
    else:
        raise ProfileError(f"unknown source kind {source.kind!r}")
    return {
        "schema_version": SCHEMA_VERSION,
        "name": source.name,
        "profiled_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "seconds": round(time.monotonic() - started, 2),
        "source": described,
        "raw_values": top_values and any("top_values" in c for t in tables for c in _entries(t)),
        "tables": tables,
        "likely_foreign_keys": likely,
        "suggested_invariants": invariants,
    }


def _entries(t: dict):
    return t["columns"] if "columns" in t else t["fields"].values()


# ------------------------------------------------------------------ storage

def profiles_dir(project_root: Path | None = None) -> Path:
    from amigo import settings

    return (project_root or settings.PROJECT_ROOT) / "profiles"


def save(profile: dict, folder: Path | None = None) -> Path:
    folder = folder or profiles_dir()
    if not NAME.match(profile["name"]):
        raise ProfileError(f"invalid profile name {profile['name']!r}")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{profile['name']}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False, default=str) + "\n")
    tmp.replace(path)
    return path


def load(name: str | None = None, folder: Path | None = None) -> dict | None:
    """A saved profile by name, else the most recent one; None when there is none."""
    folder = folder or profiles_dir()
    if name is not None:
        if not NAME.match(name):
            raise ProfileError(f"invalid profile name {name!r}")
        path = folder / f"{name}.json"
        return json.loads(path.read_text()) if path.is_file() else None
    files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []
    return json.loads(files[0].read_text()) if files else None


def saved(folder: Path | None = None) -> list[str]:
    folder = folder or profiles_dir()
    return sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []
