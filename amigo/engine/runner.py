"""The chunk engine: load a run, resume it, finalize it.

One chunk is one destination transaction:
    claim (row lock) -> COPY source range into landing -> transform -> verify
    -> delete the landing rows -> mark done -> COMMIT
A failed check or SQL error rolls the whole chunk back, then a second small
transaction records why. Landing rows are inserted and deleted inside the
chunk's own transaction, so they are never visible to anyone else and a crash
leaves none behind.
"""

import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

import psycopg
from psycopg import sql

from amigo import settings
from amigo.checker.checks import ChunkOutcome, check_chunk, quarantine_key_diff, sample_mismatches
from amigo.checker.config import Config, Table, load_config
from amigo.checker.report import CheckResult, Failure, KeyRange, Report
from amigo.checker.run import connect_readonly, run_checks
from amigo.connectors import SourceConnector, open_source
from amigo.engine import ddl, ledger, sandbox
from amigo.engine.connections import connect_writer, read_dsn
from amigo.engine.plan import Chunk
from amigo.engine.transform import bind

ADVISORY_LOCK_KEY = 0x616D69676F  # "amigo": one engine process per destination at a time
LOCK_WAIT = "60s"

EventSink = Callable[[dict], None]


class EngineError(RuntimeError):
    pass


@dataclass
class ChunkResult:
    table: str
    seq: int
    lo: int
    hi: int
    status: str  # done | failed | error
    worker: str
    failed_checks: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class RunSummary:
    run_id: str
    status: str
    chunks: dict[str, int]  # status -> count
    problems: list[ChunkResult]  # failed or error chunks from this invocation


# ------------------------------------------------------------------ public API


def load(
    config_path: "str | Path | Config",
    transforms: dict[str, str],
    db: str = "target",
    mode: str = "full",
    workers: int = 4,
    run_id: str | None = None,
    on_event: EventSink | None = None,
) -> RunSummary:
    """Start a new run: rebuild app_next from scratch, plan chunks, load them.

    `config_path` may be a Config object (an orchestrator's snapshot). Either way
    the config is stored in the ledger, and resume / finalize use that copy.
    """
    cfg = config_path if isinstance(config_path, Config) else load_config(config_path)
    source_label = "(snapshot)" if isinstance(config_path, Config) else str(Path(config_path).resolve())
    _check_transforms(cfg, transforms)
    run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
    with connect_writer(db) as dst, open_source(cfg) as src:
        _lock_destination(dst)
        ddl.ensure_meta(dst)
        ledger.ensure_tables(dst)
        blocking = ledger.blocking_runs(dst, cfg.target_schema)
        if blocking:
            raise EngineError(
                f"{cfg.target_schema} belongs to an unfinished run {blocking}: resume or abandon a loading "
                "run; finalize a loaded one; cut over or reject a verified one (amigo cutover / amigo reject)"
            )
        chunks, cfg = _plan(src, cfg, mode)
        ddl.recreate_shadow_schema(dst, cfg.target_ddl.schema_file, cfg.target_schema)
        run = ledger.Run(run_id, source_label, cfg.name, mode, cfg.target_schema,
                         workers, transforms, "loading", None, cfg.model_dump(mode="json"))
        ledger.create_run(dst, run, chunks)
        dst.commit()
        _emit(on_event, type="run", run_id=run_id, status="loading", chunks=len(chunks))
        return _execute(dst, cfg, run, db, on_event)


def resume(run_id: str, db: str = "target", workers: int | None = None, on_event: EventSink | None = None) -> RunSummary:
    """Finish an interrupted run: skip done chunks, process pending ones."""
    with connect_writer(db) as dst:
        _lock_destination(dst)
        run = ledger.get_run(dst, run_id)
        if run.status != "loading":
            if run.status in ("loaded", "verified", "cut_over", "rolled_back"):
                return RunSummary(run_id, run.status, ledger.count_by_status(dst, run_id), [])
            raise EngineError(f"run {run_id} is {run.status}; start a new run instead")
        if workers:
            run.workers = workers
        cfg = _run_config(run)
        _emit(on_event, type="run", run_id=run_id, status="resuming")
        return _execute(dst, cfg, run, db, on_event)


def abandon(run_id: str, db: str = "target") -> None:
    """Give up on an interrupted run so a new one can start."""
    with connect_writer(db) as dst:
        _lock_destination(dst)
        if ledger.get_run(dst, run_id, for_update=True).status != "loading":
            raise EngineError(f"only an interrupted (loading) run can be abandoned: {run_id}")
        ledger.set_run_status(dst, run_id, "abandoned")
        dst.commit()


def finalize(run_id: str, db: str = "target") -> Report:
    """FINAL_CHECK: secondary indexes, then foreign keys (NOT VALID + VALIDATE),
    then the full checker on read-only connections. Marks the run verified or failed."""
    with connect_writer(db) as dst:
        _lock_destination(dst)
        run = ledger.get_run(dst, run_id)
        if run.mode != "full" or run.status != "loaded":
            raise EngineError(f"finalize needs a loaded full run; {run_id} is a {run.mode} run, {run.status}")
        cfg = _run_config(run)
        ddl.apply_file_in_schema(dst, cfg.target_ddl.indexes_file, run.target_schema)
        constraints = _add_and_validate_constraints(dst, cfg, run.target_schema)
        dst.commit()
        with _checker_source(cfg) as src, connect_readonly(read_dsn(db)) as tgt:
            report = run_checks(cfg, src, tgt, run_id, run.target_schema)
        report = _with_checks(report, constraints)
        ledger.set_run_status(dst, run_id, "verified" if report.passed else "failed", report.model_dump(mode="json"))
        dst.commit()
    return report


# ------------------------------------------------------------------ execution


def _execute(dst: psycopg.Connection, cfg: Config, run: ledger.Run, db: str, on_event: EventSink | None) -> RunSummary:
    """Process every pending chunk, table by table in config (FK) order."""
    with open_source(cfg) as src:
        for table in cfg.tables:
            src.create_landing(dst, table)
    dst.commit()

    stop = FailFast()
    problems: list[ChunkResult] = []
    with ChunkBatcher(on_event, run.run_id, run.mode) as batch:
        for table in cfg.tables:
            text = run.transforms[table.name]
            statement = text if sandbox.is_python(text) else bind(text)
            problems += _run_workers(cfg, run, db, table, statement, stop, batch)
            if not stop.is_set():
                # Chunks a just-killed session still had locked were skipped; wait for them.
                problems += _worker_loop("drain", cfg, run, db, table, statement, stop, batch, wait=True)
            if stop.is_set():
                break

    counts = ledger.count_by_status(dst, run.run_id)
    if problems:
        status = "failed"
    elif counts.get("pending"):
        raise EngineError(f"run {run.run_id} stopped with pending chunks: {counts}")
    else:
        status = "verified" if run.mode == "sample" else "loaded"
    ledger.set_run_status(dst, run.run_id, status)
    dst.commit()
    _vacuum_landing(dst, cfg)
    _emit(on_event, type="run", run_id=run.run_id, status=status, chunks=counts)
    return RunSummary(run.run_id, status, counts, problems)


class ChunkBatcher:
    """Coalesces chunk status changes (running, done, failed, error) into one
    `chunks` event per interval, so a 10,000-chunk run emits a bounded number of
    events instead of one or two per chunk. The latest status of a chunk wins."""

    def __init__(self, sink: EventSink | None, run_id: str, mode: str, interval_s: float = 0.25):
        self.sink, self.run_id, self.mode, self.interval_s = sink, run_id, mode, interval_s
        self._pending: dict[tuple[str, int], dict] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Self:
        if self.sink:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="amigo-chunk-events")
            self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
        self.flush()

    def update(self, table: str, seq: int, status: str, **extra) -> None:
        if self.sink:
            with self._lock:
                self._pending[(table, seq)] = {"table": table, "seq": seq, "status": status, **extra}

    def flush(self) -> None:
        with self._lock:
            updates, self._pending = list(self._pending.values()), {}
        if updates and self.sink:
            self.sink({"type": "chunks", "run_id": self.run_id, "mode": self.mode,
                       "updates": sorted(updates, key=lambda u: (u["table"], u["seq"]))})

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            self.flush()


class FailFast:
    """Fail-fast that doesn't depend on worker timing.

    After a chunk fails, no chunk *after* it is claimed, but every chunk *before*
    it still runs. So the first failing chunk (lowest sequence) is the same in
    every run of the same transform, whatever the workers' timing; later
    in-flight chunks may also fail, and are recorded, but feedback uses only
    the first one.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.first_failed: int | None = None
        self.aborted = False

    def failed(self, seq: int) -> None:
        with self._lock:
            self.first_failed = seq if self.first_failed is None else min(self.first_failed, seq)

    def abort(self) -> None:
        self.aborted = True

    def is_set(self) -> bool:
        return self.aborted or self.first_failed is not None


def _run_workers(cfg, run, db, table, statement, stop, batch: ChunkBatcher) -> list[ChunkResult]:
    with ThreadPoolExecutor(max_workers=run.workers, thread_name_prefix="amigo") as pool:
        futures = [
            pool.submit(_worker_loop, f"w{i + 1}", cfg, run, db, table, statement, stop, batch)
            for i in range(run.workers)
        ]
        problems: list[ChunkResult] = []
        for f in futures:
            try:
                problems += f.result()
            except BaseException:
                stop.abort()
                raise
        return problems


def _worker_loop(worker, cfg, run, db, table, statement, stop, batch: ChunkBatcher, wait=False) -> list[ChunkResult]:
    """Claim and process chunks of one table until none are left or the run stops."""
    problems = []
    with connect_writer(db, autocommit=True) as dst, open_source(cfg) as src:
        while not stop.aborted:
            result = _process_chunk(dst, src, cfg, run, table, statement, worker, wait, below_seq=stop.first_failed,
                                    on_claim=lambda c: batch.update(c.table, c.seq, "running", worker=worker))
            if result is None:
                break
            batch.update(result.table, result.seq, result.status, worker=worker,
                         **({"failed_checks": result.failed_checks} if result.failed_checks else {}))
            if result.status != "done":
                problems.append(result)
                stop.failed(result.seq)  # fail fast: only chunks before this one are still claimed
    return problems


class _ChunkRejected(Exception):
    def __init__(self, chunk: Chunk, error: str | None = None, failure: dict | None = None):
        self.chunk, self.error, self.failure = chunk, error, failure


def _process_chunk(dst, src: SourceConnector, cfg: Config, run: ledger.Run, table: Table, statement: str, worker: str,
                   wait: bool, below_seq: int | None = None, on_claim=None) -> ChunkResult | None:
    """One chunk. The outer transaction holds the claim (a row lock) until the
    outcome is recorded; the chunk's own work runs in a savepoint, so a failure
    rolls back its data without ever releasing the claim. (Releasing it between
    the rollback and recording the failure would let another worker claim and
    run the same chunk again.)"""
    with dst.transaction():
        if wait:
            dst.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
        chunk = ledger.claim(dst, run.run_id, table.name, wait=wait, below_seq=below_seq)
        if chunk is None:
            return None
        if on_claim:
            on_claim(chunk)
        try:
            with dst.transaction():  # savepoint: the chunk's data
                landing = f"amigo_landing.{table.source_table.split('.')[-1]}"
                if sandbox.is_python(statement):  # streamed from the source through the sandbox; no landing rows
                    try:
                        sandbox.run_chunk(dst, code=statement, rows=src.iter_rows(table, chunk.lo, chunk.hi),
                                          names=frozenset(c.name for c in table.columns),
                                          schema=run.target_schema, table=table.name,
                                          quarantine_table=cfg.quarantine_table, run_id=run.run_id)
                    except sandbox.SandboxError as exc:
                        raise _ChunkRejected(chunk, error=f"python: {exc}") from exc
                else:
                    src.copy_to_landing(dst, table, chunk.lo, chunk.hi)
                    try:
                        dst.execute(statement, {"lo": chunk.lo, "hi": chunk.hi, "run_id": run.run_id})
                    except psycopg.Error as exc:
                        raise _ChunkRejected(chunk, error=_one_line(exc)) from exc
                rng = KeyRange(lo=chunk.lo, hi=chunk.hi)
                outcome = check_chunk(src.checker_handle, dst, cfg, table, run.target_schema, run.run_id, rng)
                if not outcome.passed:
                    raise _ChunkRejected(chunk, failure=_explain(src.checker_handle, dst, cfg, table, run, outcome))
                _clear_landing(dst, landing, table.key, chunk)
                ledger.mark_done(dst, run.run_id, chunk, worker, _digests(outcome))
        except _ChunkRejected as rejected:  # rolled back to the savepoint; the claim is still held
            ledger.mark_failed(dst, run.run_id, chunk, worker, error=rejected.error, failure=rejected.failure)
            return ChunkResult(chunk.table, chunk.seq, chunk.lo, chunk.hi, "error" if rejected.error else "failed",
                               worker, sorted(rejected.failure or {}), rejected.error)
    return ChunkResult(chunk.table, chunk.seq, chunk.lo, chunk.hi, "done", worker)


def _explain(src, dst, cfg: Config, table: Table, run: ledger.Run, outcome: ChunkOutcome) -> dict:
    """Failure details for the ledger, gathered before the chunk rolls back."""
    rng = outcome.key_range
    failures: dict[str, Failure] = {}
    if outcome.row_count:
        failures[f"{table.name}.row_count"] = outcome.row_count
    if outcome.content_hash:
        outcome.content_hash.samples = sample_mismatches(src, dst, cfg, table, run.target_schema, rng)
        failures[f"{table.name}.content_hash"] = outcome.content_hash
    if outcome.quarantine:
        missing, wrong = quarantine_key_diff(src, dst, cfg, table, run.run_id, rng)
        outcome.quarantine.missing_from_quarantine, outcome.quarantine.wrongly_quarantined = missing, wrong
        failures[f"{table.name}.quarantine"] = outcome.quarantine
    return {name: f.model_dump(mode="json") for name, f in failures.items()}


def _digests(outcome: ChunkOutcome) -> dict:
    return {
        "source_rows": outcome.source.total,
        "loaded_rows": outcome.target.loaded,
        "rejected_rows": outcome.target.rejected,
        "source_hash": outcome.source.rows_hash,
        "target_hash": outcome.target.rows_hash,
    }


def _vacuum_landing(dst: psycopg.Connection, cfg: Config) -> None:
    """Every chunk inserts then deletes its landing rows, leaving dead tuples;
    reclaim that space once the run stops writing. VACUUM can't run in a
    transaction, so switch the connection to autocommit for it."""
    dst.autocommit = True
    try:
        for table in cfg.tables:
            landing = sql.Identifier("amigo_landing", table.source_table.split(".")[-1])
            dst.execute(sql.SQL("VACUUM {}").format(landing))
    finally:
        dst.autocommit = False


def _clear_landing(dst, landing: str, key: str, chunk: Chunk) -> None:
    dst.execute(
        sql.SQL("DELETE FROM {} WHERE {} >= %s AND {} < %s").format(
            sql.Identifier(*landing.split(".")), sql.Identifier(key), sql.Identifier(key)
        ),
        (chunk.lo, chunk.hi),
    )


# ------------------------------------------------------------------ helpers


def _run_config(run: ledger.Run) -> Config:
    """The config the run started with (ledger copy); older ledgers fall back to the file."""
    return Config.model_validate(run.config_json) if run.config_json else load_config(run.config_path)


def _plan(src: SourceConnector, cfg: Config, mode: str) -> tuple[list[Chunk], Config]:
    """The run's chunks, and the config the run uses: for a sample run, a table sampled by
    reference gets a source filter (stored with the run, so resume and the checks use it too)."""
    planned = {t.name: src.plan_chunks(t, t.chunk_rows) for t in cfg.tables}
    if mode != "sample":
        return [c for t in cfg.tables for c in planned[t.name]], cfg
    for t in cfg.tables:
        if t.sample == "edges":
            planned[t.name] = _edges(planned[t.name])
    by_name = {t.name: t for t in cfg.tables}
    tables = []
    for t in cfg.tables:
        if t.sample == "referenced":
            where = _referenced_filter(src.checker_handle, t,
                                       [(by_name[r.table], r.column, planned[r.table]) for r in t.referenced_by])
            t = t.model_copy(update={"source_filter": where})
            planned[t.name] = [c for c in planned[t.name] if src.has_rows(t, c)]
        tables.append(t)
    return [c for t in tables for c in planned[t.name]], cfg.model_copy(update={"tables": tables})


def _referenced_filter(src, parent: Table, refs: list[tuple[Table, str, list[Chunk]]]) -> str:
    """`s.<key> IN (...)`: the keys that the sampled chunks of each child table point at."""
    parts = []
    for child, column, chunks in refs:
        ranges = " OR ".join(f"c.{_ident(src, child.key)} >= {c.lo} AND c.{_ident(src, child.key)} < {c.hi}"
                             for c in chunks) or "false"
        parts.append(f"SELECT c.{_ident(src, column)} FROM {_ident(src, *child.source_table.split('.'))} AS c "
                     f"WHERE {ranges}")
    return f"s.{_ident(src, parent.key)} IN ({' UNION '.join(parts)})"


def _ident(conn, *names: str) -> str:
    return sql.Identifier(*names).as_string(conn)


def _edges(chunks: list[Chunk]) -> list[Chunk]:
    """First, middle and last chunk."""
    if not chunks:
        return []
    return [chunks[i] for i in sorted({0, len(chunks) // 2, len(chunks) - 1})]


def _check_transforms(cfg: Config, transforms: dict[str, str]) -> None:
    missing = [t.name for t in cfg.tables if t.name not in transforms]
    if missing:
        raise EngineError(f"no transform for table(s): {missing}")
    for table in cfg.tables:
        text = transforms[table.name]
        if sandbox.is_python(text):
            if "python" not in table.transform_languages:
                raise EngineError(f"{table.name}: Python transforms aren't allowed for this table "
                                  '(transform_languages in the checker config)')
            try:
                sandbox.check_code(text)
            except ValueError as exc:
                raise EngineError(f"{table.name}: {exc}") from exc
        else:
            if "sql" not in table.transform_languages:
                raise EngineError(f"{table.name}: SQL transforms aren't allowed for this table")
            bind(text)  # raises TransformError without :lo / :hi


@contextmanager
def _checker_source(cfg: Config) -> Iterator:
    """What the final check reads the source through: for Postgres a read-only, repeatable-read
    connection (one snapshot for the whole check); for a document source, its connector."""
    if cfg.source.kind == "postgres":
        with connect_readonly(settings.source_dsn()) as conn:
            yield conn
    else:
        with open_source(cfg) as src:
            yield src.checker_handle


def _lock_destination(dst: psycopg.Connection) -> None:
    """Session advisory lock: one engine process per destination. Waits a little,
    because a just-killed process's session can take a moment to go away."""
    dst.execute(f"SET lock_timeout = '{LOCK_WAIT}'")
    try:
        dst.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
    except psycopg.errors.LockNotAvailable as exc:
        raise EngineError("another engine process is working on this destination") from exc
    dst.execute("RESET lock_timeout")
    dst.commit()


def _add_and_validate_constraints(dst, cfg: Config, schema: str) -> list[CheckResult]:
    """ADD CONSTRAINT ... NOT VALID then VALIDATE (from the constraints file).
    A validation failure is a failed check, not a crash."""
    try:
        with dst.transaction():
            ddl.apply_file_in_schema(dst, cfg.target_ddl.constraints_file, schema)
    except psycopg.errors.IntegrityError as exc:
        name = exc.diag.constraint_name or "unknown"
        return [CheckResult(
            name=f"constraint.{name}", kind="constraint", passed=False,
            description="foreign key added NOT VALID, then VALIDATE CONSTRAINT",
            failures=[Failure(key_range=None, message=_one_line(exc))],
        )]
    names = [r[0] for r in dst.execute(
        "SELECT conname FROM pg_constraint WHERE connamespace = to_regnamespace(%s) AND contype = 'f' ORDER BY 1",
        (schema,),
    )]
    return [CheckResult(name=f"constraint.{n}", kind="constraint", passed=True,
                        description="foreign key added NOT VALID, then VALIDATE CONSTRAINT") for n in names]


def _with_checks(report: Report, extra: list[CheckResult]) -> Report:
    checks = extra + report.checks
    passed = sum(c.passed for c in checks)
    return report.model_copy(update={
        "checks": checks, "checks_passed": passed, "checks_total": len(checks), "passed": passed == len(checks),
    })


def _one_line(exc: Exception) -> str:
    return " ".join(str(exc).split())


def _emit(sink: EventSink | None, **event) -> None:
    if sink:
        sink(event)
