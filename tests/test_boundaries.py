"""Architectural rules from CLAUDE.md, enforced by reading the source code."""

import ast
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from amigo import settings
from amigo.checker.config import Table

AMIGO = settings.REPO_ROOT / "amigo"


def python_files(package: Path):
    return sorted(package.rglob("*.py"))


def imported_modules(path: Path) -> set[str]:
    """Absolute module names imported by a file (relative imports resolved)."""
    tree = ast.parse(path.read_text())
    package = ".".join(path.relative_to(settings.REPO_ROOT).with_suffix("").parts[:-1])
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # from ..agent import x
                base = package.split(".")[: len(package.split(".")) - node.level + 1]
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            found.add(module)
            found |= {f"{module}.{alias.name}" for alias in node.names}
    return found


def imports_package(path: Path, package: str) -> bool:
    return any(m == package or m.startswith(package + ".") for m in imported_modules(path))


def test_checker_does_not_import_agent():
    offenders = [p for p in python_files(AMIGO / "checker") if imports_package(p, "amigo.agent")]
    assert not offenders, f"checker imports agent: {offenders}"


def test_agent_does_not_import_checker():
    offenders = [p for p in python_files(AMIGO / "agent") if imports_package(p, "amigo.checker")]
    assert not offenders, f"agent imports checker: {offenders}"


def test_import_detector_catches_relative_and_absolute_imports(tmp_path, monkeypatch):
    """Guard the guard: the detector must see every import style."""
    monkeypatch.setattr(settings, "REPO_ROOT", tmp_path)
    pkg = tmp_path / "amigo" / "checker"
    pkg.mkdir(parents=True)
    samples = ["import amigo.agent", "from amigo.agent import x", "from amigo import agent", "from ..agent import tools"]
    for i, line in enumerate(samples):
        f = pkg / f"m{i}.py"
        f.write_text(line + "\n")
        assert imports_package(f, "amigo.agent"), line
    clean = pkg / "clean.py"
    clean.write_text("from amigo.checker import config\nimport amigo_agent_like\n")
    assert not imports_package(clean, "amigo.agent")


WRITE_DSN_NAMES = ("target_write_dsn", "TARGET_WRITE_DSN")
ALLOWED_WRITERS = {AMIGO / "engine", AMIGO / "cutover"}


def test_only_engine_and_cutover_use_the_target_write_connection():
    offenders = []
    for path in python_files(AMIGO):
        if path == AMIGO / "settings.py" or any(path.is_relative_to(d) for d in ALLOWED_WRITERS):
            continue
        text = path.read_text()
        if any(name in text for name in WRITE_DSN_NAMES):
            offenders.append(str(path.relative_to(settings.REPO_ROOT)))
    assert not offenders, f"only amigo/engine and amigo/cutover may use the target write DSN: {offenders}"


LANDING_READ = re.compile(r"\b(FROM|JOIN)\s+amigo_landing\b", re.IGNORECASE)


def test_checker_never_reads_landing_tables():
    files = python_files(AMIGO / "checker") + sorted((settings.REPO_ROOT / "configs").glob("*.toml"))
    offenders = [str(p) for p in files if LANDING_READ.search(p.read_text())]
    assert not offenders, f"checker must read the real source, not landing tables: {offenders}"


def test_config_refuses_a_landing_source_table():
    with pytest.raises(ValidationError, match="never amigo_landing"):
        Table(name="orders", source_table="amigo_landing.orders", columns=[])
