"""Users, tokens, settings and login attempts, in the same SQLite file as runs.

Passwords: scrypt with a per-user salt. Tokens: random, shown once, stored as
SHA-256 hashes. Nothing secret is ever stored in plain text.
"""

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

ROLES = ("viewer", "operator", "approver", "admin")
# Roles don't include each other (PLAN.md, "Permissions"). Every role can read.
PERMISSIONS: dict[str, set[str]] = {
    "read": set(ROLES),
    "operate": {"operator"},  # start runs and dry runs, resume
    "decide": {"approver"},  # approve (cutover), reject, roll back
    "admin": {"admin"},  # users, tokens, endpoints, column tags, settings, connections
}

SESSION_TTL_S = 12 * 3600
LOCKOUT_FAILURES = 5
LOCKOUT_S = 15 * 60
RATE_WINDOW_S = 60
RATE_PER_USERNAME = 10
RATE_PER_CLIENT = 20
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
MIN_PASSWORD_LENGTH = 12

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    roles         TEXT NOT NULL,           -- JSON list
    disabled      INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    id           TEXT PRIMARY KEY,
    username     TEXT NOT NULL REFERENCES users (username),
    kind         TEXT NOT NULL CHECK (kind IN ('api', 'session')),
    name         TEXT NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,     -- sha256; the token itself is never stored
    created_at   REAL NOT NULL,
    expires_at   REAL,
    last_used_at REAL,
    revoked_at   REAL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL                    -- JSON
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    username TEXT NOT NULL,
    client   TEXT NOT NULL,
    success  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS setup_code (
    id         INTEGER PRIMARY KEY CHECK (id = 1),  -- at most one: the code amigo serve printed last
    code_hash  TEXT NOT NULL,                       -- sha256; the code itself is never stored
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempts_user ON login_attempts (username, ts);
CREATE INDEX IF NOT EXISTS login_attempts_client ON login_attempts (client, ts);
"""

# The first admin, from the setup screen, gets every role: one person setting up their own install.
SETUP_ROLES = list(ROLES)
SETUP_USERNAME_KEY = "(setup)"  # login_attempts name for setup tries, so they are throttled like logins
# No 0/O or 1/I/L, so a code read off a terminal is typed right the first time.
SETUP_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

# reveal_roles: the roles an admin has allowed to reveal raw values of tagged columns, one sample row at a
# time, each reveal audited. Empty by default: nobody can.
# profile_top_values: source profiles list the top values of low-cardinality columns (never tagged or
# personal-looking ones), and such a profile may reach internal endpoints only. Off by default.
DEFAULT_SETTINGS = {"separation_of_duties": True, "reveal_roles": [], "profile_top_values": False}


class AuthError(Exception):
    pass


class SetupCodeError(AuthError):
    """The setup code didn't match, or setup is already done."""


class LoginBlocked(AuthError):
    def __init__(self, reason: str, retry_after: int, newly_locked: bool = False):
        super().__init__(reason)
        self.reason, self.retry_after, self.newly_locked = reason, retry_after, newly_locked


@dataclass(frozen=True)
class Principal:
    username: str
    roles: frozenset[str]
    via: str  # "session" | "token"
    token_id: str = field(default="", compare=False)

    def reveal_role(self, reveal_roles: list[str]) -> str | None:
        """The role that lets this user reveal tagged values (an admin grants it to roles), or None."""
        allowed = set(reveal_roles) & self.roles
        return min(allowed, key=ROLES.index) if allowed else None

    def acting_role(self, permission: str) -> str | None:
        """The role that grants `permission` (for the audit log), or None."""
        allowed = PERMISSIONS[permission] & self.roles
        return min(allowed, key=ROLES.index) if allowed else None


def check_password_rules(username: str, password: str) -> None:
    """At least 12 characters, and not the username (ignoring case and spaces)."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if password.strip().casefold() == username.strip().casefold():
        raise AuthError("password must not be the username")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return "scrypt${n}${r}${p}${salt}${hash}".format(
        **SCRYPT, salt=base64.b64encode(salt).decode(), hash=base64.b64encode(digest).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, expected = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), dklen=32, n=int(n), r=int(r), p=int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, base64.b64decode(expected))


def _normal_code(code: str) -> str:
    """A setup code as typed: case, spaces and dashes don't matter."""
    return "".join(ch for ch in code.upper() if ch.isalnum())


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# A real hash to compare against for unknown usernames, so timing doesn't reveal which names exist.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


class AuthStore:
    def __init__(self, path, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)

    def _q(self, sql: str, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    # ------------------------------------------------------------------ users

    def create_user(self, username: str, password: str, roles: list[str]) -> None:
        self._check_roles(roles)
        check_password_rules(username, password)
        if self.get_user(username):
            raise AuthError(f"user {username!r} already exists")
        self._q("INSERT INTO users (username, password_hash, roles, created_at) VALUES (?, ?, ?, ?)",
                (username, hash_password(password), json.dumps(sorted(set(roles))), self.clock()))

    def update_user(self, username: str, *, roles: list[str] | None = None, disabled: bool | None = None,
                    password: str | None = None) -> None:
        if not self.get_user(username):
            raise AuthError(f"no user {username!r}")
        if roles is not None:
            self._check_roles(roles)
            self._q("UPDATE users SET roles = ? WHERE username = ?", (json.dumps(sorted(set(roles))), username))
        if disabled is not None:
            self._q("UPDATE users SET disabled = ? WHERE username = ?", (int(disabled), username))
            if disabled:  # end every session and token at once
                self._q("UPDATE tokens SET revoked_at = ? WHERE username = ? AND revoked_at IS NULL",
                        (self.clock(), username))
        if password is not None:
            check_password_rules(username, password)
            self._q("UPDATE users SET password_hash = ? WHERE username = ?", (hash_password(password), username))

    def get_user(self, username: str) -> dict | None:
        rows = self._q("SELECT username, roles, disabled, created_at FROM users WHERE username = ?", (username,))
        return {**dict(rows[0]), "roles": json.loads(rows[0]["roles"])} if rows else None

    def list_users(self) -> list[dict]:
        return [{**dict(r), "roles": json.loads(r["roles"])}
                for r in self._q("SELECT username, roles, disabled, created_at FROM users ORDER BY username")]

    @staticmethod
    def _check_roles(roles: list[str]) -> None:
        unknown = set(roles) - set(ROLES)
        if unknown or not roles:
            raise AuthError(f"roles must be a non-empty subset of {ROLES}; unknown: {sorted(unknown)}")

    # ------------------------------------------------------------------ login

    def login(self, username: str, password: str, client: str) -> tuple[Principal, str]:
        """Check throttling, verify the password, record the attempt, open a session."""
        self._check_throttle(username, client)
        rows = self._q("SELECT password_hash, disabled FROM users WHERE username = ?", (username,))
        ok = verify_password(password, rows[0]["password_hash"] if rows else _DUMMY_HASH) and bool(rows) \
            and not rows[0]["disabled"]
        self._q("INSERT INTO login_attempts (ts, username, client, success) VALUES (?, ?, ?, ?)",
                (self.clock(), username, client, int(ok)))
        if not ok:
            if self._consecutive_failures(username) >= LOCKOUT_FAILURES:
                raise LoginBlocked("account locked after repeated failures", LOCKOUT_S, newly_locked=True)
            raise AuthError("invalid username or password")
        token = self.create_token(username, "login session", kind="session", ttl_s=SESSION_TTL_S)
        return self.authenticate(token), token

    def _consecutive_failures(self, username: str) -> int:
        """Failures since the last success, within the lockout window."""
        since = self.clock() - LOCKOUT_S
        last_ok = self._q("SELECT max(ts) FROM login_attempts WHERE username = ? AND success = 1", (username,))[0][0]
        return self._q("SELECT count(*) FROM login_attempts WHERE username = ? AND success = 0 AND ts > ? "
                       "AND ts > ?", (username, since, last_ok or 0))[0][0]

    def _check_throttle(self, username: str, client: str) -> None:
        now = self.clock()
        if self._consecutive_failures(username) >= LOCKOUT_FAILURES:
            last = self._q("SELECT max(ts) FROM login_attempts WHERE username = ? AND success = 0", (username,))[0][0]
            raise LoginBlocked("account locked after repeated failures", int(last + LOCKOUT_S - now) + 1)
        window = now - RATE_WINDOW_S
        if self._q("SELECT count(*) FROM login_attempts WHERE username = ? AND ts > ?",
                   (username, window))[0][0] >= RATE_PER_USERNAME:
            raise LoginBlocked("too many login attempts for this username", RATE_WINDOW_S)
        if self._q("SELECT count(*) FROM login_attempts WHERE client = ? AND ts > ?",
                   (client, window))[0][0] >= RATE_PER_CLIENT:
            raise LoginBlocked("too many login attempts from this address", RATE_WINDOW_S)

    # ------------------------------------------------------------------ tokens

    def create_token(self, username: str, name: str, kind: str = "api", ttl_s: float | None = None) -> str:
        token = f"amg_{secrets.token_urlsafe(32)}"
        now = self.clock()
        self._q("INSERT INTO tokens (id, username, kind, name, token_hash, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"tok_{secrets.token_hex(6)}", username, kind, name, _token_hash(token), now,
                 now + ttl_s if ttl_s else None))
        return token

    def authenticate(self, token: str) -> Principal | None:
        rows = self._q(
            "SELECT t.id, t.kind, t.expires_at, t.revoked_at, u.username, u.roles, u.disabled "
            "FROM tokens t JOIN users u USING (username) WHERE t.token_hash = ?", (_token_hash(token),))
        if not rows:
            return None
        r = rows[0]
        if r["revoked_at"] or r["disabled"] or (r["expires_at"] and r["expires_at"] < self.clock()):
            return None
        self._q("UPDATE tokens SET last_used_at = ? WHERE id = ?", (self.clock(), r["id"]))
        return Principal(r["username"], frozenset(json.loads(r["roles"])),
                         "session" if r["kind"] == "session" else "token", r["id"])

    def revoke_token(self, token_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                                     (self.clock(), token_id))
        return cur.rowcount == 1

    def list_tokens(self) -> list[dict]:
        return [dict(r) for r in self._q(
            "SELECT id, username, kind, name, created_at, expires_at, last_used_at, revoked_at FROM tokens "
            "WHERE kind = 'api' ORDER BY created_at DESC")]

    # ------------------------------------------------------------------ first-run setup

    def needs_setup(self) -> bool:
        """True while no user exists: nobody can sign in, and the setup screen is shown instead."""
        return not self._q("SELECT 1 FROM users LIMIT 1")

    def new_setup_code(self) -> str | None:
        """A new one-time code for the setup screen, replacing any earlier one; None once a user exists.

        `amigo serve` prints it, so only someone who can see the server's output can create the first admin.
        """
        if not self.needs_setup():
            self._q("DELETE FROM setup_code")
            return None
        code = "-".join("".join(secrets.choice(SETUP_ALPHABET) for _ in range(4)) for _ in range(3))
        self._q("INSERT INTO setup_code (id, code_hash, created_at) VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET code_hash = excluded.code_hash, created_at = excluded.created_at",
                (_token_hash(_normal_code(code)), self.clock()))
        return code

    def complete_setup(self, code: str, username: str, password: str, client: str) -> tuple[Principal, str]:
        """Create the first admin (every role) with the code amigo serve printed, and sign them in.

        Tries are throttled and locked out like logins. The code works once: it is deleted with the user's
        creation, in one transaction, so two tries at once can't both succeed.
        """
        self._check_throttle(SETUP_USERNAME_KEY, client)
        self._check_roles(SETUP_ROLES)
        username = username.strip()
        if not username:
            raise AuthError("choose a username")
        check_password_rules(username, password)
        password_hash = hash_password(password)
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                has_users = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
                row = conn.execute("SELECT code_hash FROM setup_code WHERE id = 1").fetchone()
                ok = (not has_users and row is not None
                      and hmac.compare_digest(row["code_hash"], _token_hash(_normal_code(code))))
                conn.execute("INSERT INTO login_attempts (ts, username, client, success) VALUES (?, ?, ?, ?)",
                             (self.clock(), SETUP_USERNAME_KEY, client, int(ok)))
                if ok:
                    conn.execute("INSERT INTO users (username, password_hash, roles, created_at) VALUES (?, ?, ?, ?)",
                                 (username, password_hash, json.dumps(sorted(SETUP_ROLES)), self.clock()))
                    conn.execute("DELETE FROM setup_code")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        if has_users:
            raise SetupCodeError("setup is already done; sign in instead")
        if not ok:
            raise SetupCodeError("that isn't the setup code amigo serve printed (restarting it prints a new one)")
        return self.login(username, password, client)

    # ------------------------------------------------------------------ settings

    def get_settings(self) -> dict:
        stored = {r["key"]: json.loads(r["value"]) for r in self._q("SELECT key, value FROM settings")
                  if r["key"] in DEFAULT_SETTINGS}
        return DEFAULT_SETTINGS | stored

    def tested_models(self) -> dict:
        """Endpoints whose last Test on the setup page passed, with the model and URL that were tested."""
        rows = self._q("SELECT value FROM settings WHERE key = 'models_tested'")
        return json.loads(rows[0]["value"]) if rows else {}

    def mark_model_tested(self, name: str, fingerprint: dict | None) -> None:
        """Record (or, with None, forget) a passing Test of one endpoint."""
        tested = self.tested_models()
        if fingerprint is None:
            tested.pop(name, None)
        else:
            tested[name] = fingerprint
        self._q("INSERT INTO settings (key, value) VALUES ('models_tested', ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (json.dumps(tested),))

    def connection_tests(self) -> dict:
        """The last Test of each saved connection: {slot: {"fingerprint", "ok", "message"}}. The
        fingerprint is a hash of the connection string, so a result only counts for what was tested."""
        rows = self._q("SELECT value FROM settings WHERE key = 'connection_tests'")
        return json.loads(rows[0]["value"]) if rows else {}

    def record_connection_test(self, slot: str, fingerprint: str, ok: bool, message: str) -> None:
        tests = self.connection_tests() | {slot: {"fingerprint": fingerprint, "ok": ok, "message": message}}
        self._q("INSERT INTO settings (key, value) VALUES ('connection_tests', ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (json.dumps(tests),))

    def forget_connection_tests(self, slots: list[str]) -> None:
        tests = {k: v for k, v in self.connection_tests().items() if k not in slots}
        self._q("INSERT INTO settings (key, value) VALUES ('connection_tests', ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (json.dumps(tests),))

    def set_setting(self, key: str, value) -> None:
        if key not in DEFAULT_SETTINGS:
            raise AuthError(f"unknown setting {key!r}")
        if key == "reveal_roles":
            if not isinstance(value, list) or set(value) - set(ROLES):
                raise AuthError(f"reveal_roles must be a list of roles from {ROLES}")
            value = sorted(set(value), key=ROLES.index)
        elif key in ("separation_of_duties", "profile_top_values") and not isinstance(value, bool):
            raise AuthError(f"{key} must be true or false")
        self._q("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))
