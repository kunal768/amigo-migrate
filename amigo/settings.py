"""Settings: the project folder, and connections read from the environment (and its `.env`).

A project folder holds `amigo.toml`, `configs/`, `tasks/` and `.env` (`amigo init`
creates one). Amigo uses the folder named by AMIGO_PROJECT, else the nearest folder
at or above the current directory that has an `amigo.toml`, else the current
directory. This repository is the demo project.

Only `amigo/engine/` and `amigo/cutover/` may call `target_write_dsn()`;
tests/test_boundaries.py enforces that.
"""

import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent  # the source checkout (tests, scripts, the UI build)
PROJECT_FILE = "amigo.toml"


def find_project(start: Path | None = None) -> Path:
    if os.environ.get("AMIGO_PROJECT"):
        return Path(os.environ["AMIGO_PROJECT"]).resolve()
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / PROJECT_FILE).is_file():
            return folder
    return here


PROJECT_ROOT = find_project()
load_dotenv(PROJECT_ROOT / ".env")


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set; copy .env.example to .env")
    return value


def source_dsn() -> str:
    """Source database, as amigo_reader (SELECT-only)."""
    return _require("SOURCE_DSN")


def staging_dsn() -> str:
    """Staging database, as amigo_writer (sample runs, tests)."""
    return _require("STAGING_DSN")


def staging_read_dsn() -> str:
    """Staging database, as amigo_reader (SELECT-only)."""
    return _require("STAGING_READ_DSN")


def target_read_dsn() -> str:
    """Target database, as amigo_reader (SELECT-only)."""
    return _require("TARGET_READ_DSN")


def target_write_dsn() -> str:
    """Target database, as amigo_writer. Engine and cutover only."""
    return _require("TARGET_WRITE_DSN")


def state_db_path() -> Path:
    """SQLite file for orchestrator runs, events and the audit log."""
    return Path(os.environ.get("AMIGO_STATE_DB") or PROJECT_ROOT / "amigo.sqlite")


def models_path() -> Path:
    """Model endpoints file. Tests and the M4 gate point this at a test-only file."""
    return Path(os.environ.get("AMIGO_MODELS_FILE") or PROJECT_ROOT / "configs" / "models.toml")


def project() -> dict:
    """The `[project]` table of amigo.toml: name, and the default checker config and task by name."""
    path = PROJECT_ROOT / PROJECT_FILE
    data = tomllib.loads(path.read_text()).get("project", {}) if path.is_file() else {}
    return {"name": PROJECT_ROOT.name, "config": "demo", "task": "demo", **data}


def default_config() -> Path:
    return configs_dir() / f"{project()['config']}.toml"


def default_task() -> Path:
    return tasks_dir() / f"{project()['task']}.md"


def configs_dir() -> Path:
    return PROJECT_ROOT / "configs"


def tasks_dir() -> Path:
    return PROJECT_ROOT / "tasks"


def ui_dist() -> Path:
    """The built UI: shipped inside the package (pip install), else the checkout's frontend/dist."""
    packaged = Path(__file__).resolve().parent / "ui"
    return packaged if (packaged / "index.html").is_file() else REPO_ROOT / "frontend" / "dist"


def cookie_secure() -> bool:
    """Set AMIGO_COOKIE_SECURE=1 when Amigo is served over HTTPS."""
    return os.environ.get("AMIGO_COOKIE_SECURE", "0") == "1"
