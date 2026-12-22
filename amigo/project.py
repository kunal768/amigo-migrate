"""`amigo init`: a new project folder from the templates in amigo/templates/project."""

import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent / "templates" / "project"
RENAMED = {"env.example": ".env.example", "gitignore": ".gitignore"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")


class InitError(RuntimeError):
    pass


def init_project(folder: str | Path, name: str | None = None) -> list[Path]:
    """Create the project's files. Refuses to overwrite anything. Returns the files written."""
    folder = Path(folder).resolve()
    name = name or folder.name
    if not NAME.match(name):
        raise InitError(f"invalid project name {name!r}: letters, digits, spaces, '.', '_' and '-'")
    files = {src: folder / RENAMED.get(src.name, str(src.relative_to(TEMPLATES)))
             for src in sorted(TEMPLATES.rglob("*")) if src.is_file()}
    existing = [str(dst.relative_to(folder)) for dst in files.values() if dst.exists()]
    if existing:
        raise InitError(f"{folder} already has {', '.join(existing)}; nothing was written")
    for src, dst in files.items():
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(src.read_text().replace("{name}", name))
    return list(files.values())
