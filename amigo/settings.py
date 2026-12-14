"""Connection settings, read from the environment (and `.env`).

Only `amigo/engine/` and `amigo/cutover/` may call `target_write_dsn()`;
tests/test_boundaries.py enforces that.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")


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
    return Path(os.environ.get("AMIGO_STATE_DB") or REPO_ROOT / "amigo.sqlite")


def models_path() -> Path:
    """Model endpoints file. Tests and the M4 gate point this at a test-only file."""
    return Path(os.environ.get("AMIGO_MODELS_FILE") or REPO_ROOT / "configs" / "models.toml")


def cookie_secure() -> bool:
    """Set AMIGO_COOKIE_SECURE=1 when Amigo is served over HTTPS."""
    return os.environ.get("AMIGO_COOKIE_SECURE", "0") == "1"
