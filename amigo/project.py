"""`amigo init`: a new project folder from the templates in amigo/templates/project."""

import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent / "templates" / "project"
RENAMED = {"env.example": ".env.example", "gitignore": ".gitignore"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")


class InitError(RuntimeError):
    pass


def is_example(path: Path) -> bool:
    """Whether a file is still exactly what `amigo init` wrote there (with any project name)."""
    template = TEMPLATES / path.parent.name / path.name
    if not template.is_file() or not path.is_file():
        return False
    pattern = "(.*?)".join(re.escape(part) for part in template.read_text().split("{name}"))
    return re.fullmatch(pattern, path.read_text(), flags=re.DOTALL) is not None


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
