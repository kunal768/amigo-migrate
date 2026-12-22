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
from amigo.envfile import set_values, unset_values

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


def clear(slot: Slot) -> None:
    """Forget a saved connection (the project's .env and this process)."""
    unset_values(settings.PROJECT_ROOT / ".env", [slot.env])


def fingerprint(env: str) -> str | None:
    """A hash of the saved connection string: test results are kept per string, never the string."""
    dsn = os.environ.get(env)
    return hashlib.sha256(dsn.encode()).hexdigest()[:16] if dsn else None


def test(slot: Slot, values: dict | None = None, database: str | None = None) -> dict:
    """Try the connection (the form's values if given, else the saved one) and say what it can do.
    `database` is the MongoDB source database from the checker config, whose write access is checked."""
    if values and any(values.get(k) for k in ("url", "host")):
        dsn = merged(slot.env, values) if slot.kind == "postgres" else values["url"]
    else:
        dsn = os.environ.get(slot.env)
    if not dsn:
        return {"ok": False, "message": "Not set yet."}
    if slot.kind == "mongodb":
        return test_mongodb(dsn, database)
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


# What a read-only MongoDB login must not be able to do on the source database, and the built-in roles
# that allow some of it. A custom role is judged by its privileges, which connectionStatus lists.
MONGO_WRITE_ACTIONS = frozenset({
    "insert", "update", "remove", "createCollection", "dropCollection", "dropDatabase", "createIndex",
    "dropIndex", "renameCollectionSameDB", "collMod", "convertToCapped", "bypassDocumentValidation",
})
MONGO_WRITE_ROLES = frozenset({
    "readWrite", "dbOwner", "dbAdmin", "userAdmin", "root", "restore", "__system", "clusterAdmin",
    "readWriteAnyDatabase", "dbAdminAnyDatabase", "userAdminAnyDatabase",
})
_MONGO_HINT = (" Give Amigo a user with only the read role on the source database, for example: "
               "db.createUser({user: \"amigo_reader\", pwd: \"...\", roles: [{role: \"read\", db: \"<source>\"}]}).")


def _mongo_client(uri: str):
    """The MongoDB client for a connection test. Tests replace this with a fake."""
    from pymongo import MongoClient

    return MongoClient(uri, serverSelectionTimeoutMS=CONNECT_TIMEOUT_S * 1000)


def mongo_write_access(status: dict, database: str | None) -> list[str]:
    """What the logged-in user may change on `database` (any database when it is None), from
    connectionStatus with showPrivileges: true. Empty means read-only."""
    info = status.get("authInfo", status)

    def on_source(db: str | None) -> bool:
        return database is None or db in (database, "", None)

    found = []
    for role in info.get("authenticatedUserRoles", []):
        name, db = role.get("role"), role.get("db")
        if name in MONGO_WRITE_ROLES and (on_source(db) or name.endswith("AnyDatabase") or db == "admin"):
            found.append(f"role {name} on {db}")
    for privilege in info.get("authenticatedUserPrivileges", []):
        resource = privilege.get("resource", {})
        if resource.get("cluster"):
            continue  # cluster actions (serverStatus, killop...) change no documents
        if not (resource.get("anyResource") or on_source(resource.get("db"))):
            continue
        actions = sorted(MONGO_WRITE_ACTIONS & set(privilege.get("actions", [])))
        if actions:
            where = "any resource" if resource.get("anyResource") else (
                f"{resource.get('db') or 'every database'}.{resource.get('collection') or '*'}")
            found.append(f"{', '.join(actions)} on {where}")
    return found


def test_mongodb(uri: str, database: str | None = None) -> dict:
    """Connect, then prove from the server's own answer that the login can only read the source database."""
    try:
        from pymongo.errors import PyMongoError
    except ImportError:
        return {"ok": False, "message": "MongoDB support isn't installed: pip install \"amigo-migrate[mongodb]\""}
    database = database or describe_dsn(uri, "mongodb").get("database")
    try:
        client = _mongo_client(uri)
        try:
            version = client.server_info().get("version", "?")
            status = client[database or "admin"].command({"connectionStatus": 1, "showPrivileges": True})
        finally:
            client.close()
    except PyMongoError as exc:
        return {"ok": False, "message": f"Couldn't connect ({type(exc).__name__})."}
    info = status.get("authInfo", {})
    if not info.get("authenticatedUsers"):
        return {"ok": False, "not_read_only": True,
                "message": f"Connected to MongoDB {version}, but the connection is not logged in as a user, so "
                           "Amigo can't prove it is read-only. A MongoDB without access control lets anyone write; "
                           "turn on authorization and connect as a user." + _MONGO_HINT}
    if writes := mongo_write_access(status, database):
        user = info["authenticatedUsers"][0].get("user", "?")
        shown = "; ".join(writes[:3]) + (f"; and {len(writes) - 3} more" if len(writes) > 3 else "")
        return {"ok": False, "not_read_only": True,
                "message": f"Connected, but user {user} is not read-only ({shown})." + _MONGO_HINT}
    where = f" on {database}" if database else ""
    return {"ok": True, "message": f"Connected to MongoDB {version}. The user can only read{where}."}


def _short(exc: Exception) -> str:
    """The first line of a connection error, which says what failed (host, auth, database) without the
    password: libpq never echoes it."""
    first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return f"Couldn't connect: {first}"
