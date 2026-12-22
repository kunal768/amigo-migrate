"""Write settings into the project's `.env` from the UI, the same file the CLI reads.

Only the given keys change: other lines, comments and order are kept. A commented-out
`# KEY=...` line is replaced in place. The file is written atomically and readable by its
owner only, and the running process sees the new values at once (os.environ).
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

KEY = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class EnvFileError(ValueError):
    pass


def set_values(path: Path, values: dict[str, str]) -> None:
    for key, value in values.items():
        if not KEY.match(key):
            raise EnvFileError(f"invalid setting name {key!r}")
        if any(ch in value for ch in "\r\n\0"):
            raise EnvFileError(f"{key}: the value can't contain a line break")
    lines = path.read_text().splitlines() if path.exists() else []
    pending = dict(values)
    out: list[str] = []
    for line in lines:
        m = re.match(r"^\s*#?\s*([A-Z][A-Z0-9_]*)\s*=", line)
        if m and m.group(1) in pending:
            key = m.group(1)
            out.append(f"{key}={_quote(pending.pop(key))}")
        else:
            out.append(line)
    if pending:
        if out and out[-1].strip():
            out.append("")
        out.extend(f"{k}={_quote(v)}" for k, v in pending.items())
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(out) + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    os.environ.update(values)


def unset_values(path: Path, keys: list[str]) -> None:
    """Remove settings: their `KEY=...` lines go (commented-out lines stay), and so do their values in
    os.environ. Other lines, comments and order are kept."""
    if path.exists():
        lines = path.read_text().splitlines()
        kept = [line for line in lines
                if not ((m := re.match(r"^\s*([A-Z][A-Z0-9_]*)\s*=", line)) and m.group(1) in keys)]
        if kept != lines:
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.", suffix=".tmp")
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write("\n".join(kept) + "\n")
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
    for key in keys:
        os.environ.pop(key, None)


def _quote(value: str) -> str:
    """Bare when python-dotenv reads it back unchanged; single quotes otherwise."""
    if value and re.fullmatch(r"[A-Za-z0-9_./:@%+=,?&~-]+", value):
        return value
    if "'" in value:
        raise EnvFileError("the value can't contain a single quote")
    return f"'{value}'"
