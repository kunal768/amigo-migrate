"""Setting and testing the target's write connection from the UI.

It lives in amigo/engine because only the engine and cutover may hold the target's write
connection (CLAUDE.md, tests/test_boundaries.py). The API saves and tests it through
these functions and never sees the password.
"""

from __future__ import annotations

import os

from amigo import connections, settings
from amigo.envfile import set_values

TARGET_WRITE_ENV = "TARGET_WRITE_DSN"
SLOT = connections.Slot("target_write", TARGET_WRITE_ENV, "postgres", False, "Target (read-write)",
                        "Loads the shadow copy and swaps it in at cutover. Only the engine uses it.")


def describe() -> dict:
    return connections.describe(SLOT)


def fingerprint() -> str | None:
    return connections.fingerprint(TARGET_WRITE_ENV)


def save(values: dict) -> dict:
    dsn = connections.merged(TARGET_WRITE_ENV, values)
    set_values(settings.PROJECT_ROOT / ".env", {TARGET_WRITE_ENV: dsn})
    return describe()


def test(values: dict | None = None) -> dict:
    if values and any(values.get(k) for k in ("url", "host")):
        dsn = connections.merged(TARGET_WRITE_ENV, values)
    else:
        dsn = os.environ.get(TARGET_WRITE_ENV)
    if not dsn:
        return {"ok": False, "message": "Not set yet."}
    return connections.test_postgres(dsn, read_only=False)
