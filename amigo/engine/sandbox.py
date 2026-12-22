"""Python transforms, run in a locked-down Docker sandbox, one chunk at a time.

A Python transform is the text of a module that starts with the line `# amigo: python` and defines

    def transform(rows):
        for row in rows:              # one dict per source row of this chunk, in key order
            ...
            yield {"id": row["id"], ...}          # a target row: target column -> value
            yield reject(row["id"], "a reason")   # or: set the source row aside in quarantine

Values arrive as JSON: numbers, strings, booleans and null; timestamps, dates and numerics arrive as
text (ISO 8601 for timestamps). A target row may leave columns out (they load as NULL) but may not
name a column the target table doesn't have.

The code runs in a container with no network, a read-only filesystem, a small /tmp, no capabilities,
a non-root user and limits on memory, CPU, processes and time. It never sees the database: the engine
streams the chunk's source rows into it as JSON lines and streams the rows it yields back out into
`COPY`, so neither side holds the chunk in memory. The checker then checks the chunk exactly as it
checks a SQL transform.

Error messages from the transform go to the ledger (and from there to the model) without any quoted
text that isn't a column name, because a quoted value could be a tagged column's value.
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import re
import subprocess
import tempfile
import threading
import uuid
from dataclasses import dataclass, field

import psycopg
from psycopg import sql

from amigo.engine.connections import connect_source
from amigo.engine.transform import check_code, is_python  # noqa: F401  (re-exported for the engine)


class SandboxError(RuntimeError):
    """The chunk can't be transformed: the code failed, broke a limit or wrote a bad row. One line."""


@dataclass(frozen=True)
class Limits:
    image: str = field(default_factory=lambda: os.environ.get("AMIGO_SANDBOX_IMAGE", "python:3.12-slim"))
    memory: str = "256m"
    cpus: str = "1"
    pids: int = 64
    timeout_s: float = field(default_factory=lambda: float(os.environ.get("AMIGO_SANDBOX_TIMEOUT_S", "120")))


def docker_command(name: str, limits: Limits) -> list[str]:
    """The container: nothing it doesn't need. The runner is passed with -c, so nothing is mounted."""
    return [
        "docker", "run", "--rm", "-i", "--name", name,
        "--network", "none",
        "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
        "--user", "65534:65534",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", limits.memory, "--memory-swap", limits.memory, "--cpus", limits.cpus,
        "--pids-limit", str(limits.pids),
        "--env", "PYTHONDONTWRITEBYTECODE=1",
        limits.image, "python", "-I", "-S", "-c", RUNNER,
    ]


# The program inside the container. The first stdin line is {"code": ...}; then one JSON source row
# per line. It writes one JSON line per output: {"t": "row", "v": {...}}, {"t": "reject", ...}, and
# on failure {"t": "error", ...} and exit status 1.
RUNNER = r'''
import json, sys, traceback
out = sys.stdout
def emit(obj):
    out.write(json.dumps(obj, default=str, ensure_ascii=False) + "\n")
class _Reject:
    __slots__ = ("key", "reason")
    def __init__(self, key, reason):
        self.key, self.reason = key, reason
def reject(key, reason):
    return _Reject(key, reason)
try:
    header = json.loads(sys.stdin.readline())
    namespace = {"__name__": "transform", "reject": reject}
    exec(compile(header["code"], "<transform>", "exec"), namespace)
    rows = (json.loads(line) for line in sys.stdin if line.strip())
    for item in namespace["transform"](rows) or ():
        if isinstance(item, _Reject):
            emit({"t": "reject", "key": item.key, "reason": str(item.reason)})
        elif isinstance(item, dict):
            emit({"t": "row", "v": item})
        else:
            raise TypeError("transform yielded a " + type(item).__name__ + "; yield dicts or reject(key, reason)")
    out.flush()
except BaseException as exc:
    tb = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == "<transform>"]
    emit({"t": "error", "type": type(exc).__name__, "line": tb[-1].lineno if tb else None, "message": str(exc)})
    out.flush()
    sys.exit(1)
'''


def _json_default(value):
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, decimal.Decimal | uuid.UUID):
        return str(value)
    if isinstance(value, bytes | memoryview):
        return bytes(value).hex()
    if isinstance(value, dt.timedelta):
        return str(value)
    raise TypeError(f"can't send a {type(value).__name__} to a Python transform")


_QUOTED = re.compile(r"""'([^'\n]*)'|"([^"\n]*)\"""")


def safe_message(message: str, names: frozenset[str]) -> str:
    """The first line of an error message, with quoted text that isn't a known column name replaced."""
    first = (message or "").splitlines()[0] if message else ""
    return _QUOTED.sub(lambda m: m.group(0) if (m.group(1) or m.group(2)) in names else "<value>", first)[:300]


def target_columns(dst: psycopg.Connection, schema: str, table: str) -> list[str]:
    rows = dst.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
                       "ORDER BY ordinal_position", (schema, table)).fetchall()
    if not rows:
        raise SandboxError(f"no table {schema}.{table} to load into")
    return [r[0] for r in rows]


@dataclass
class ChunkLoad:
    loaded: int = 0
    rejected: int = 0


def run_chunk(src: psycopg.Connection, dst: psycopg.Connection, *, code: str, source_table: str, key: str,
              lo: int, hi: int, where: str | None, schema: str, table: str, quarantine_table: str, run_id: str,
              limits: Limits | None = None, command: list[str] | None = None) -> ChunkLoad:
    """Transform one chunk in the sandbox and load its rows into `schema.table` (and its rejects into the
    quarantine table) on `dst`, inside the caller's transaction. `command` replaces the Docker command
    (tests of the streaming protocol only; the engine never sets it)."""
    limits = limits or Limits()
    columns = target_columns(dst, schema, table)
    described = src.execute(sql.SQL("SELECT * FROM {} AS s WHERE false").format(
        sql.Identifier(*source_table.split(".")))).description or []
    names = frozenset(columns) | frozenset(d.name for d in described)  # quoted names stay in error messages
    name = f"amigo-sandbox-{uuid.uuid4().hex[:12]}"
    proc = subprocess.Popen(command or docker_command(name, limits), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)
    timed_out = threading.Event()

    def kill() -> None:
        timed_out.set()
        if command is None:
            try:
                subprocess.run(["docker", "kill", name], capture_output=True, check=False, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
        proc.kill()

    timer = threading.Timer(limits.timeout_s, kill)
    writer_error: list[BaseException] = []

    def feed() -> None:
        """Source rows -> the sandbox, from a server-side cursor (never the whole chunk in memory)."""
        query = sql.SQL("SELECT s.* FROM {} AS s WHERE s.{} >= %s AND s.{} < %s{} ORDER BY s.{}").format(
            sql.Identifier(*source_table.split(".")), sql.Identifier(key), sql.Identifier(key),
            sql.SQL(f" AND ({where})") if where else sql.SQL(""), sql.Identifier(key))
        try:
            proc.stdin.write(json.dumps({"code": code}) + "\n")
            with connect_source() as reader, reader.transaction(), \
                    reader.cursor(name=f"amigo_sandbox_{uuid.uuid4().hex[:8]}") as cur:
                cur.itersize = 2000
                cur.execute(query, (lo, hi))
                cols = [d.name for d in cur.description]
                for row in cur:
                    proc.stdin.write(json.dumps(dict(zip(cols, row)), default=_json_default, ensure_ascii=False) + "\n")
        except (BrokenPipeError, ValueError):  # the sandbox stopped reading: its own error explains why
            pass
        except BaseException as exc:  # noqa: BLE001  (reported after the sandbox exits)
            writer_error.append(exc)
        finally:
            try:
                proc.stdin.close()
            except (BrokenPipeError, ValueError, OSError):
                pass

    feeder = threading.Thread(target=feed, name=f"{name}-feed", daemon=True)
    result, error = ChunkLoad(), None
    timer.start()
    feeder.start()
    try:
        with tempfile.TemporaryFile("w+", encoding="utf-8") as rejects:
            target = sql.SQL("COPY {} ({}) FROM STDIN").format(
                sql.Identifier(schema, table), sql.SQL(", ").join(sql.Identifier(c) for c in columns))
            known = set(columns)
            with dst.cursor() as cur, cur.copy(target) as copy:
                for line in proc.stdout:
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        error = "the transform wrote something that isn't a row to standard output (print?)"
                        break
                    kind = msg.get("t")
                    if kind == "row":
                        row = msg.get("v") or {}
                        unknown = sorted(set(row) - known)
                        if unknown:
                            shown = [c if c.isidentifier() and len(c) < 64 else "<name>" for c in unknown[:3]]
                            error = f"the transform wrote column(s) {', '.join(shown)} that {schema}.{table} doesn't have"
                            break
                        copy.write_row([_cell(row.get(c)) for c in columns])
                        result.loaded += 1
                    elif kind == "reject":
                        rejects.write(json.dumps([str(msg.get("key")), str(msg.get("reason"))[:200]]) + "\n")
                        result.rejected += 1
                    elif kind == "error":
                        where_ = f" at line {msg['line']}" if msg.get("line") else ""
                        error = f"{msg.get('type', 'Error')}{where_}: {safe_message(msg.get('message', ''), names)}"
                        break
                if error is not None:  # stop the container and abandon the COPY (the caller rolls back)
                    if not timed_out.is_set():
                        kill()
                        timed_out.clear()  # stopped for the error above, not for time
                    raise SandboxError(error)
            proc.wait(timeout=30)
            if timed_out.is_set():
                raise SandboxError(f"the Python transform ran longer than {limits.timeout_s:g} seconds and was stopped")
            if proc.returncode != 0:
                raise SandboxError(_exit_reason(proc.returncode, proc.stderr.read()))
            feeder.join(timeout=30)
            if writer_error:
                raise SandboxError(f"reading the source rows failed: {type(writer_error[0]).__name__}")
            rejects.seek(0)
            if result.rejected:
                q = sql.SQL("COPY {} (run_id, table_name, source_key, reason) FROM STDIN").format(
                    sql.Identifier(*quarantine_table.split(".")))
                with dst.cursor() as cur, cur.copy(q) as copy:
                    for line in rejects:
                        k, reason = json.loads(line)
                        copy.write_row([run_id, table, k, reason])
    except SandboxError:
        raise
    except psycopg.Error as exc:
        if timed_out.is_set():
            raise SandboxError(f"the Python transform ran longer than {limits.timeout_s:g} seconds and was stopped") from exc
        raise SandboxError(f"loading the transform's rows failed: {safe_message(str(exc), names)}") from exc
    finally:
        timer.cancel()
        if proc.poll() is None:
            kill()
        for stream in (proc.stdout, proc.stderr):
            stream.close()
        proc.wait(timeout=30)
    return result


def _cell(value):
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False)
    return value


def _exit_reason(code: int, stderr: str) -> str:
    if code == 137:
        return "the Python transform was stopped: it used more memory than the sandbox allows (or was killed)"
    if code == 125:  # Docker itself failed (no daemon, no image): its message holds no row data
        return f"the sandbox didn't start: {(stderr or '').strip().splitlines()[-1][:200] if stderr.strip() else 'docker error'}"
    if code == 127:
        return "the sandbox didn't start: docker isn't installed"
    return f"the Python transform exited with status {code}"
