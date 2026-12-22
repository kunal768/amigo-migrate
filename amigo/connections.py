"""The database connections an install needs, set and tested from the UI.

Each slot is one connection string in the project's `.env`. Passwords never leave this
module: `describe` returns host, port, database and user only. The target's write
connection is the one exception to living here: it belongs to amigo/engine
(amigo/engine/writer_setup.py), the only code allowed to hold it.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass

import psycopg
from psycopg.conninfo import conninfo_to_dict

from amigo import settings
from amigo.envfile import set_values

CONNECT_TIMEOUT_S = 5


@dataclass(frozen=True)
class Slot:
    name: str
    env: str
    kind: str  # "postgres" or "mongodb"
    read_only: bool
    title: str
    purpose: str


SLOTS: dict[str, Slot] = {s.name: s for s in (
    Slot("source", "SOURCE_DSN", "postgres", True, "Source (read-only)",
         "The database you migrate from. Amigo only reads it."),
    Slot("source_mongodb", "SOURCE_MONGODB_URI", "mongodb", True, "Source, MongoDB (read-only)",
         "Instead of a Postgres source, when the checker config says [source] kind = \"mongodb\"."),
    Slot("staging", "STAGING_DSN", "postgres", False, "Staging (read-write)",
         "A scratch database for dry runs and sample loads. Amigo writes here."),
    Slot("staging_read", "STAGING_READ_DSN", "postgres", True, "Staging (read-only)",
         "The checker reads staging through this read-only role."),
    Slot("target_read", "TARGET_READ_DSN", "postgres", True, "Target (read-only)",
         "The database you migrate into, read by the checker and the agent."),
)}


class ConnectionDetailsError(ValueError):
    """A connection's details are invalid."""


def dsn_from(values: dict) -> str:
    """A connection string from the form: either `url` as given, or host/port/database/user/password."""
    if url := (values.get("url") or "").strip():
        return url
    host, database, user = (str(values.get(k) or "").strip() for k in ("host", "database", "user"))
    if not host or not database or not user:
        raise ConnectionDetailsError("host, database and user are needed (or a full connection URL)")
    port = str(values.get("port") or "5432").strip()
    if not port.isdigit():
        raise ConnectionDetailsError("the port must be a number")
    password = values.get("password") or ""
    auth = _pct(user) + (f":{_pct(password)}" if password else "")
    return f"postgresql://{auth}@{_pct(host)}:{port}/{_pct(database)}"


def _pct(text: str) -> str:
    """Percent-encode one URL part (RFC 3986 unreserved characters stay). Written out here because
    only amigo/models may import urllib (tests/test_models.py)."""
    return "".join(c if c.isascii() and (c.isalnum() or c in "-._~") else "".join(f"%{b:02X}" for b in c.encode())
                   for c in text)


_MONGO = re.compile(r"^mongodb(?:\+srv)?://(?:(?P<user>[^:@/]*)(?::[^@/]*)?@)?(?P<host>[^/:?,]+)(?::(?P<port>\d+))?[^/?]*(?:/(?P<db>[^?]*))?")


def describe_dsn(dsn: str | None, kind: str = "postgres") -> dict:
    """Where a connection points, without its password."""
    if not dsn:
        return {"configured": False}
    if kind == "mongodb":
        m = _MONGO.match(dsn)
        if not m:
            return {"configured": True, "invalid": True}
        return {"configured": True, "host": m["host"], "port": int(m["port"]) if m["port"] else None,
                "database": m["db"] or None, "user": m["user"] or None}
    try:
        info = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError:
        return {"configured": True, "invalid": True}
    return {"configured": True, "host": info.get("host"), "port": int(info["port"]) if info.get("port") else None,
            "database": info.get("dbname"), "user": info.get("user"), "secret_set": bool(info.get("password"))}


def describe(slot: Slot) -> dict:
    return {"name": slot.name, "title": slot.title, "purpose": slot.purpose, "kind": slot.kind,
            "read_only": slot.read_only, "env": slot.env, **describe_dsn(os.environ.get(slot.env), slot.kind)}


def merged(slot_env: str, values: dict) -> str:
    """The new connection string; a blank password keeps the saved one."""
    if values.get("url") or values.get("password"):
        return dsn_from(values)
    saved = os.environ.get(slot_env)
    old = conninfo_to_dict(saved) if saved else {}
    return dsn_from({**values, "password": old.get("password", "")})


def save(slot: Slot, values: dict) -> dict:
    dsn = merged(slot.env, values) if slot.kind == "postgres" else (values.get("url") or "").strip()
    if not dsn:
        raise ConnectionDetailsError("a connection URL is needed")
    set_values(settings.PROJECT_ROOT / ".env", {slot.env: dsn})
    return describe(slot)


def fingerprint(env: str) -> str | None:
    """A hash of the saved connection string: test results are kept per string, never the string."""
    dsn = os.environ.get(env)
    return hashlib.sha256(dsn.encode()).hexdigest()[:16] if dsn else None


def test(slot: Slot, values: dict | None = None) -> dict:
    """Try the connection (the form's values if given, else the saved one) and say what it can do."""
    if values and any(values.get(k) for k in ("url", "host")):
        dsn = merged(slot.env, values) if slot.kind == "postgres" else values["url"]
    else:
        dsn = os.environ.get(slot.env)
    if not dsn:
        return {"ok": False, "message": "Not set yet."}
    if slot.kind == "mongodb":
        return _test_mongodb(dsn)
    return test_postgres(dsn, read_only=slot.read_only)


def test_postgres(dsn: str, *, read_only: bool) -> dict:
    from amigo.checker.verify import VerifyRefused, assert_select_only

    try:
        with psycopg.connect(dsn, connect_timeout=CONNECT_TIMEOUT_S) as conn:
            conn.read_only = True
            version = conn.execute("SHOW server_version").fetchone()[0]
            if read_only:
                try:
                    assert_select_only(conn, "this role")
                except VerifyRefused as exc:
                    hint = (" Run REVOKE CREATE ON SCHEMA public FROM PUBLIC; as the database owner if every role "
                            "may create in public (the default before PostgreSQL 15, and in some dumps)."
                            if "CREATE on schema" in str(exc) else "")
                    return {"ok": False, "not_read_only": True,
                            "message": f"Connected, but {str(exc).removeprefix('this role: ')}{hint}"}
                return {"ok": True, "message": f"Connected to PostgreSQL {version}. The role is read-only."}
            can_create = conn.execute("SELECT has_database_privilege(current_database(), 'CREATE')").fetchone()[0]
            if not can_create:
                return {"ok": False, "message": f"Connected to PostgreSQL {version}, but this role can't create "
                                                "schemas in the database, which Amigo needs here."}
            return {"ok": True, "message": f"Connected to PostgreSQL {version}. The role can create schemas."}
    except psycopg.OperationalError as exc:
        return {"ok": False, "message": _short(exc)}
    except psycopg.Error as exc:
        return {"ok": False, "message": f"Connected, but a check failed: {type(exc).__name__}"}


def _test_mongodb(uri: str) -> dict:
    try:
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError
    except ImportError:
        return {"ok": False, "message": "MongoDB support isn't installed: pip install \"amigo-migrate[mongodb]\""}
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=CONNECT_TIMEOUT_S * 1000)
        version = client.server_info().get("version", "?")
        client.close()
        return {"ok": True, "message": f"Connected to MongoDB {version}."}
    except PyMongoError as exc:
        return {"ok": False, "message": f"Couldn't connect ({type(exc).__name__})."}


def _short(exc: Exception) -> str:
    """The first line of a connection error, which says what failed (host, auth, database) without the
    password: libpq never echoes it."""
    first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return f"Couldn't connect: {first}"
