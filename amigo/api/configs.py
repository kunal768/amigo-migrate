"""Admin edits to configs/: validated before writing, comments preserved
(tomlkit), written atomically, and returned as a diff for the audit log.
Edits apply to later runs only: a running run uses its snapshot."""

import difflib
import os
import re
import tempfile
from pathlib import Path

import tomlkit

from amigo.checker.config import load_config
from amigo.models.endpoints import load_endpoints

NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# Fields an admin may edit. `stub` is left out on purpose: a stub endpoint never belongs in configs/models.toml.
ENDPOINT_FIELDS = {"base_url", "model", "api_key_env", "locality", "context_window", "max_output_tokens",
                   "timeout_seconds", "supports_tools", "tool_call_format", "supports_strict_schema",
                   "supports_prompt_caching", "max_malformed_calls_per_attempt", "prices", "tokens_per_minute",
                   "min_request_interval_s", "max_rate_limit_retries", "max_unavailable_retries",
                   "unavailable_backoff_s"}


class ConfigEditError(ValueError):
    pass


def config_path(configs_dir: Path, name: str) -> Path:
    if not NAME.match(name):
        raise ConfigEditError(f"invalid config name {name!r}")
    path = configs_dir / f"{name}.toml"
    if not path.exists() or name == "models":
        raise ConfigEditError(f"no checker config {name!r}")
    return path


def set_column_tag(path: Path, table: str, column: str, sensitive: bool) -> str:
    doc = tomlkit.parse(path.read_text())
    for t in doc.get("tables", []):
        if t.get("name") == table:
            for c in t.get("columns", []):
                if c.get("name") == column:
                    if sensitive:
                        c["sensitive"] = True
                    elif "sensitive" in c:
                        del c["sensitive"]
                    return _write_validated(path, tomlkit.dumps(doc), load_config)
    raise ConfigEditError(f"no column {table}.{column} in {path.name}")


MONGO_DATABASE = re.compile(r"^[A-Za-z0-9_-]{1,63}$")


def set_source(path: Path, kind: str, database: str | None) -> str:
    """Point a checker config at a PostgreSQL or a MongoDB source: only its [source] table changes."""
    if kind not in ("postgres", "mongodb"):
        raise ConfigEditError(f"unknown source kind {kind!r}: postgres or mongodb")
    database = (database or "").strip()
    if kind == "mongodb" and not MONGO_DATABASE.match(database):
        raise ConfigEditError("a MongoDB source needs the name of its database (letters, digits, _ and -)")
    doc = tomlkit.parse(path.read_text())
    if "source" not in doc:
        doc["source"] = tomlkit.table()
    source = doc["source"]
    source["kind"] = kind
    if kind == "mongodb":
        source["database"] = database
    else:
        source.pop("database", None)
        if set(source) == {"kind"}:  # PostgreSQL is the default: drop the table, so a switch there and back
            del doc["source"]       # restores the file's bytes (and the approval of its hash)
            return _write_validated(path, tomlkit.dumps(doc).rstrip("\n") + "\n", _valid_source)
    # Only [source] is checked: tables written for the other kind of source stop validating, and the Setup
    # page's Describe step then says what to change (a MongoDB table is keyed on _id, for example).
    return _write_validated(path, tomlkit.dumps(doc), _valid_source)


def read_source(path: Path) -> tuple[str, str | None]:
    """A config's [source] kind and database, read even when its tables don't validate; Postgres when the
    file is missing, unparsable or names no valid source."""
    import tomllib

    from amigo.checker.config import Source

    try:
        source = Source.model_validate(tomllib.loads(Path(path).read_text()).get("source", {}))
    except (OSError, ValueError):
        return "postgres", None
    return source.kind, source.database


def _valid_source(path) -> None:
    import tomllib

    from amigo.checker.config import Source

    Source.model_validate(tomllib.loads(Path(path).read_text()).get("source", {}))


def update_endpoint(path: Path, name: str, changes: dict) -> str:
    unknown = set(changes) - ENDPOINT_FIELDS
    if unknown:
        raise ConfigEditError(f"unknown endpoint field(s): {sorted(unknown)} (api keys are never stored here)")
    doc = tomlkit.parse(path.read_text())
    endpoints = doc.setdefault("endpoints", tomlkit.table())
    if name not in endpoints:
        if not NAME.match(name.replace("-", "_")):
            raise ConfigEditError(f"invalid endpoint name {name!r}")
        endpoints[name] = tomlkit.table()
    for key, value in changes.items():
        if value is None:  # TOML has no null: drop the key, so the field goes back to its default
            endpoints[name].pop(key, None)
        else:
            endpoints[name][key] = value
    return _write_validated(path, tomlkit.dumps(doc), load_endpoints)


def set_default_endpoint(path: Path, name: str) -> str:
    doc = tomlkit.parse(path.read_text())
    if name not in doc.get("endpoints", {}):
        raise ConfigEditError(f"no endpoint {name!r}")
    doc["default_endpoint"] = name
    return _write_validated(path, tomlkit.dumps(doc), load_endpoints)


def _write_validated(path: Path, new_text: str, validate) -> str:
    """Validate the new text as a real config file, then swap it in atomically."""
    old_text = path.read_text()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".toml")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(new_text)
        try:
            validate(tmp)
        except Exception as exc:  # pydantic, tomllib, ValueError: all mean "not a valid config"
            raise ConfigEditError(f"rejected, the file would be invalid: {exc}") from exc
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return "".join(difflib.unified_diff(old_text.splitlines(True), new_text.splitlines(True),
                                        f"a/{path.name}", f"b/{path.name}"))
