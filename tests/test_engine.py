"""The M2 gate: the chunk engine, resume after SIGKILL mid-COPY, cutover,
rollback, discard-prev, and every planted bug caught by the real engine.

Target-database tests run in file order and share one run's state: load (killed
mid-COPY) -> resume -> finalize -> cutover -> rollback. Planted bugs run in
staging so they never disturb the target.
"""

import math
import os
import signal
import subprocess
import sys
import time

import psycopg
import pytest

from amigo import settings
from amigo.cutover import CutoverError, cutover, discard_prev, rollback
from amigo.engine import ddl
from amigo.engine.faults import pause_in_copy
from amigo.engine.runner import EngineError, load
from amigo.engine.transform import TransformError
from tests import scale
from tests.approved import approve

REPO = settings.REPO_ROOT
CONFIG = REPO / "configs" / "demo.toml"
BUGS = REPO / "tests" / "planted_bugs"
# Customers are the first COPYs (10 at full size), then orders: this is about halfway
# through the orders (60 at full size).
KILL_AT_COPY = scale.chunks("customers") + math.ceil(scale.chunks("orders") / 2) - 1


def transforms(customers: str = "correct.customers.sql", orders: str = "correct.orders.sql") -> dict[str, str]:
    return {"customers": (BUGS / customers).read_text(), "orders": (BUGS / orders).read_text()}


def amigo_cli(*args: str, env: dict | None = None, input: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "amigo.cli", *args], check=False, cwd=REPO, env={**os.environ, **(env or {})},
                          input=input, capture_output=True, text=True, timeout=600)


def q(dsn: str, sql: str, params=()):
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql, params).fetchone()[0]


def target_q(sql: str, params=()):
    return q(settings.target_read_dsn(), sql, params)


def landing_rows(table: str) -> int:
    """amigo_reader has no access to amigo_landing at all (so the checker can't
    read it even by mistake); tests look with the writer role."""
    return q(settings.target_write_dsn(), f"SELECT count(*) FROM amigo_landing.{table}")


def ledger(run_id: str, sql: str):
    return target_q(sql.replace(":run", "%s"), (run_id,))


def reset_target(cfg_files) -> None:
    """Empty live `app`, no app_prev / app_next, no ledger, no landing."""
    with psycopg.connect(settings.target_write_dsn()) as conn:
        for schema in ("app_next", "app_prev", "amigo_meta", "amigo_landing"):
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        ddl.recreate_shadow_schema(conn, cfg_files.schema_file, "app")
        ddl.apply_file_in_schema(conn, cfg_files.indexes_file, "app")
        ddl.apply_file_in_schema(conn, cfg_files.constraints_file, "app")
        conn.commit()


def wait_for_engine_sessions_to_end(timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    with psycopg.connect(settings.target_write_dsn(), autocommit=True) as conn:
        while conn.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'amigo-engine'").fetchone()[0]:
            assert time.monotonic() < deadline, "killed engine's sessions never went away"
            time.sleep(0.1)


# ======================================================== fault hook


def test_fault_hook_does_nothing_when_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("AMIGO_FAULT", raising=False)
    monkeypatch.setenv("AMIGO_FAULT_FILE", str(tmp_path / "marker"))
    started = time.monotonic()
    for _ in range(1000):
        pause_in_copy()
    assert time.monotonic() - started < 0.5
    assert not (tmp_path / "marker").exists()


def test_fault_hook_ignores_other_faults(monkeypatch, tmp_path):
    monkeypatch.setenv("AMIGO_FAULT", "something_else:1")
    monkeypatch.setenv("AMIGO_FAULT_FILE", str(tmp_path / "marker"))
    pause_in_copy()
    assert not (tmp_path / "marker").exists()


# ======================================================== full load, SIGKILL mid-COPY, resume


@pytest.fixture(scope="module")
def cfg():
    from amigo.checker.config import load_config

    return load_config(CONFIG)


@pytest.fixture(scope="module", autouse=True)
def clean_up_afterwards(cfg):
    """Leave the target and staging small: each 1M-row copy costs disk in Docker."""
    yield
    reset_target(cfg.target_ddl)
    with psycopg.connect(settings.staging_dsn()) as conn:
        conn.execute("DROP SCHEMA IF EXISTS app_next CASCADE")
        conn.commit()


@pytest.fixture(scope="module")
def killed(cfg, tmp_path_factory):
    """Start a full load into the target, SIGKILL it while a chunk's COPY is in flight."""
    reset_target(cfg.target_ddl)
    marker = tmp_path_factory.mktemp("fault") / "paused"
    run_id = "run-killed-mid-copy"
    t = transforms()
    files = {}
    for table, text in t.items():
        files[table] = tmp_path_factory.mktemp(table) / f"{table}.sql"
        files[table].write_text(text)
    state_db = tmp_path_factory.mktemp("state") / "state.sqlite"
    approve(state_db, CONFIG)  # `amigo load` uses an approved contract, like every run
    proc = subprocess.Popen(
        [sys.executable, "-m", "amigo.cli", "load", "--db", "target", "--workers", "4", "--run-id", run_id,
         *(arg for table, path in files.items() for arg in ("--transform", f"{table}={path}"))],
        cwd=REPO, env={**os.environ, "AMIGO_FAULT": f"pause_in_copy:{KILL_AT_COPY}", "AMIGO_FAULT_FILE": str(marker),
                       "AMIGO_STATE_DB": str(state_db)},
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 300
    while not marker.exists():
        assert proc.poll() is None, f"engine exited before the fault fired: {proc.communicate()}"
        assert time.monotonic() < deadline, "fault never fired"
        time.sleep(0.02)

    # Prove the COPY is in flight right now, then kill.
    with psycopg.connect(settings.target_write_dsn(), autocommit=True) as conn:
        copies = conn.execute(
            """
            SELECT p.relid::regclass::text, p.command, p.tuples_processed
            FROM pg_stat_progress_copy p JOIN pg_stat_activity a USING (pid)
            WHERE a.application_name = 'amigo-engine' AND p.command = 'COPY FROM'
            """
        ).fetchall()
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait(timeout=30)
    wait_for_engine_sessions_to_end()
    return {"run_id": run_id, "copies_in_flight": copies, "returncode": proc.returncode}


def test_sigkill_landed_during_a_copy(killed):
    assert killed["returncode"] == -signal.SIGKILL
    assert ("amigo_landing.orders", "COPY FROM") in [(rel, cmd) for rel, cmd, _ in killed["copies_in_flight"]], (
        f"no COPY into amigo_landing.orders was in flight at kill time: {killed['copies_in_flight']}"
    )


def test_killed_run_is_partial_and_consistent(killed):
    run = killed["run_id"]
    assert ledger(run, "SELECT status FROM amigo_meta.runs WHERE run_id = :run") == "loading"
    done = ledger(run, "SELECT count(*) FROM amigo_meta.chunks WHERE run_id = :run AND status = 'done'")
    pending = ledger(run, "SELECT count(*) FROM amigo_meta.chunks WHERE run_id = :run AND status = 'pending'")
    bad = ledger(run, "SELECT count(*) FROM amigo_meta.chunks WHERE run_id = :run AND status IN ('failed', 'error')")
    assert done > scale.chunks("customers") and pending > 0 and bad == 0, (done, pending, bad)  # past the customers
    # Only committed chunks left data behind; the killed chunk's rows rolled back.
    assert target_q("SELECT count(*) FROM app_next.orders") == ledger(
        run, "SELECT coalesce(sum(loaded_rows), 0) FROM amigo_meta.chunks WHERE run_id = :run AND table_name = 'orders'")
    assert target_q("SELECT count(*) FROM amigo_meta.rejected_rows WHERE run_id = %s", (run,)) == ledger(
        run, "SELECT coalesce(sum(rejected_rows), 0) FROM amigo_meta.chunks WHERE run_id = :run")
    assert landing_rows("orders") == 0
    assert landing_rows("customers") == 0


@pytest.fixture(scope="module")
def resumed(killed):
    result = amigo_cli("resume", killed["run_id"], "--db", "target")
    assert result.returncode == 0, result.stdout + result.stderr
    return killed["run_id"]


def test_resume_finishes_without_duplicating_or_skipping(resumed):
    run = resumed
    assert ledger(run, "SELECT status FROM amigo_meta.runs WHERE run_id = :run") == "loaded"
    assert ledger(run, "SELECT count(*) FROM amigo_meta.chunks WHERE run_id = :run AND status <> 'done'") == 0
    for table in ("customers", "orders"):
        source_rows = q(settings.source_dsn(), f"SELECT count(*) FROM legacy.{table}")
        accounted = ledger(run, f"SELECT sum(loaded_rows + rejected_rows) FROM amigo_meta.chunks "
                                f"WHERE run_id = :run AND table_name = '{table}'")
        loaded = target_q(f"SELECT count(*) FROM app_next.{table}")
        rejected = target_q("SELECT count(*) FROM amigo_meta.rejected_rows WHERE run_id = %s AND table_name = %s",
                            (run, table))
        assert accounted == source_rows == loaded + rejected, (table, accounted, source_rows, loaded, rejected)
    assert landing_rows("orders") == 0


def test_four_workers_shared_the_load(resumed):
    workers = ledger(resumed, "SELECT count(DISTINCT worker) FROM amigo_meta.chunks WHERE run_id = :run")
    assert workers >= 4


def test_resuming_a_finished_run_does_nothing(resumed):
    before = ledger(resumed, "SELECT max(finished_at) FROM amigo_meta.chunks WHERE run_id = :run")
    result = amigo_cli("resume", resumed, "--db", "target")
    assert result.returncode == 0, result.stderr
    assert ledger(resumed, "SELECT max(finished_at) FROM amigo_meta.chunks WHERE run_id = :run") == before


@pytest.fixture(scope="module")
def finalized(resumed):
    result = amigo_cli("finalize", resumed, "--db", "target")
    assert result.returncode == 0, result.stdout + result.stderr
    return resumed


def test_final_check_passes_with_validated_foreign_key(finalized):
    report = ledger(finalized, "SELECT report FROM amigo_meta.runs WHERE run_id = :run")
    assert report["passed"], [c["name"] for c in report["checks"] if not c["passed"]]
    names = {c["name"]: c for c in report["checks"]}
    assert names["constraint.orders_customer_id_fkey"]["passed"]
    assert names["orders.content_hash"]["chunks_checked"] == scale.chunks("orders")  # every chunk (101 at full size)
    assert target_q("SELECT bool_and(convalidated) FROM pg_constraint WHERE conname = 'orders_customer_id_fkey' "
                    "AND connamespace = 'app_next'::regnamespace")
    assert target_q("SELECT count(*) FROM pg_indexes WHERE schemaname = 'app_next' "
                    "AND indexname = 'orders_customer_id_idx'") == 1
    assert ledger(finalized, "SELECT status FROM amigo_meta.runs WHERE run_id = :run") == "verified"


def test_new_run_will_not_overwrite_a_verified_app_next(finalized):
    with pytest.raises(EngineError, match="unfinished run"):
        load(CONFIG, transforms(), db="target")
    assert target_q("SELECT count(*) FROM app_next.orders") == scale.loadable_orders()


# ======================================================== cutover, rollback, discard-prev


APPROVER = "test_approver"


@pytest.fixture(scope="module")
def approver(tmp_path_factory) -> dict:
    """`amigo cutover` signs in as an Amigo user with the approver role: one, in a scratch state DB."""
    from amigo.auth import AuthStore

    db = tmp_path_factory.mktemp("state") / "state.sqlite"
    AuthStore(db).create_user(APPROVER, "approver password 1", ["approver"])
    return {"AMIGO_STATE_DB": str(db), "AMIGO_TEST_PW": "approver password 1"}


def cli_cutover(run_id: str, approver: dict) -> subprocess.CompletedProcess:
    return amigo_cli("cutover", run_id, "--user", APPROVER, "--password-env", "AMIGO_TEST_PW", "--db", "target",
                     env=approver)


def test_cutover_needs_an_approver(finalized):
    with pytest.raises(CutoverError, match="approver"):
        cutover(finalized, "   ")


def test_cutover_and_rollback(finalized, approver):
    run = finalized
    assert target_q("SELECT count(*) FROM app.orders") == 0

    result = cli_cutover(run, approver)
    assert result.returncode == 0, result.stderr
    assert target_q("SELECT count(*) FROM app.orders") == scale.loadable_orders()  # the reader sees the new live schema
    assert target_q("SELECT to_regnamespace('app_prev') IS NOT NULL")
    assert target_q("SELECT to_regnamespace('app_next') IS NULL")
    assert APPROVER in target_q("SELECT obj_description('app'::regnamespace)")  # the signed-in approver
    assert ledger(run, "SELECT status FROM amigo_meta.runs WHERE run_id = :run") == "cut_over"

    with pytest.raises(CutoverError):
        cutover(run, "Someone Else")  # already cut over

    with pytest.raises(CutoverError, match="does not match"):
        discard_prev(run, "not-the-run-id")
    assert target_q("SELECT to_regnamespace('app_prev') IS NOT NULL"), "a wrong retype must not drop app_prev"

    result = amigo_cli("rollback", run, "--db", "target")
    assert result.returncode == 0, result.stderr
    assert target_q("SELECT count(*) FROM app.orders") == 0
    assert target_q("SELECT to_regnamespace('app_prev') IS NULL")
    assert target_q("SELECT count(*) FROM app_next.orders") == scale.loadable_orders()  # rolled-back data, kept aside
    assert ledger(run, "SELECT status FROM amigo_meta.runs WHERE run_id = :run") == "rolled_back"


def test_discard_prev_needs_the_run_id_retyped(cfg, finalized, approver):
    """A second full run, cut over, then discard-prev through the CLI prompt."""
    summary = load(CONFIG, transforms(), db="target")
    assert summary.status == "loaded"
    assert amigo_cli("finalize", summary.run_id, "--db", "target").returncode == 0
    assert cli_cutover(summary.run_id, approver).returncode == 0

    wrong = amigo_cli("discard-prev", summary.run_id, "--db", "target", input="run-typo\n")
    assert wrong.returncode == 1 and "not dropped" in wrong.stderr
    assert target_q("SELECT to_regnamespace('app_prev') IS NOT NULL")

    right = amigo_cli("discard-prev", summary.run_id, "--db", "target", input=f"{summary.run_id}\n")
    assert right.returncode == 0, right.stderr
    assert target_q("SELECT to_regnamespace('app_prev') IS NULL")
    with pytest.raises(CutoverError, match="does not exist"):
        rollback(summary.run_id)
    assert target_q("SELECT count(*) FROM app.orders") == scale.loadable_orders()  # live data untouched


# ======================================================== planted bugs through the real engine (staging)

ENGINE_CATCHES = {
    "bug1_null_email_dropped.customers.sql": {"customers.row_count"},
    "bug2_full_name_truncated.customers.sql": {"customers.content_hash"},
    "bug3_created_at_as_utc.customers.sql": {"customers.content_hash"},
    "bug4_amount_rounded.orders.sql": {"orders.content_hash"},
    "bug5_orphans_loaded.orders.sql": {"orders.quarantine"},
    "bug6_orphans_dropped_silently.orders.sql": {"orders.quarantine"},
    "bug7_chunk_boundary_off_by_one.orders.sql": {"orders.row_count"},
}


def staging_ledger(run_id: str, sql: str):
    return q(settings.staging_read_dsn(), sql.replace(":run", "%s"), (run_id,))


def run_bug(bug: str):
    table = bug.split(".")[-2]
    return load(CONFIG, transforms(**{table: bug}), db="staging", workers=4)


@pytest.mark.parametrize("bug", sorted(ENGINE_CATCHES))
def test_engine_catches_planted_bug(bug):
    summary = run_bug(bug)
    # First: the transform executed. A SQL error is not a caught bug.
    errors = [p for p in summary.problems if p.status == "error"]
    assert not errors, f"{bug} raised a SQL error instead of running: {[e.error for e in errors]}"
    assert summary.chunks.get("error", 0) == 0
    # Then: the run failed fast on the checks that should catch it.
    assert summary.status == "failed"
    failed_checks = {name for p in summary.problems for name in p.failed_checks}
    assert ENGINE_CATCHES[bug] <= failed_checks, (bug, failed_checks)
    # The ledger says where: table and key range, for every failed chunk.
    for p in summary.problems:
        failure = staging_ledger(summary.run_id, f"SELECT failure FROM amigo_meta.chunks "
                                                 f"WHERE run_id = :run AND table_name = '{p.table}' AND seq = {p.seq}")
        for name in p.failed_checks:
            assert failure[name]["key_range"] == {"lo": p.lo, "hi": p.hi}
            assert p.table in failure[name]["message"]


def test_engine_with_four_workers_stops_claiming_after_a_failure():
    summary = run_bug("bug7_chunk_boundary_off_by_one.orders.sql")
    assert summary.status == "failed"
    assert summary.chunks.get("pending", 0) > scale.chunks("orders") // 2  # fail-fast: most order chunks never started
    assert len(summary.problems) <= 4  # at most the chunks already in flight


def test_retry_starts_from_a_fresh_app_next():
    """No rows from a failed attempt survive into the next run."""
    first = run_bug("bug4_amount_rounded.orders.sql")  # customers load fine, orders fail
    assert first.status == "failed"
    assert q(settings.staging_read_dsn(), "SELECT count(*) FROM app_next.customers") == scale.rows("customers")

    second = run_bug("bug1_null_email_dropped.customers.sql")  # fails on the very first customers chunks
    loaded = staging_ledger(second.run_id, "SELECT coalesce(sum(loaded_rows), 0) FROM amigo_meta.chunks "
                                           "WHERE run_id = :run AND table_name = 'customers'")
    assert q(settings.staging_read_dsn(), "SELECT count(*) FROM app_next.customers") == loaded
    assert q(settings.staging_read_dsn(), "SELECT count(*) FROM app_next.orders") == 0


def test_transform_without_chunk_bounds_is_rejected_before_any_write():
    runs_before = q(settings.staging_read_dsn(), "SELECT count(*) FROM amigo_meta.runs")
    unbounded = {**transforms(), "orders": "INSERT INTO app_next.orders SELECT * FROM amigo_landing.orders"}
    with pytest.raises(TransformError, match=":lo"):
        load(CONFIG, unbounded, db="staging")
    assert q(settings.staging_read_dsn(), "SELECT count(*) FROM amigo_meta.runs") == runs_before


def test_sample_run_loads_parents_fully_and_child_edges():
    summary = load(CONFIG, transforms(), db="staging", mode="sample")
    assert summary.status == "verified", summary.problems
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        per_table = dict(conn.execute("SELECT table_name, count(*) FROM amigo_meta.chunks WHERE run_id = %s "
                                      "GROUP BY 1", (summary.run_id,)).fetchall())
    planned_customers = q(settings.source_dsn(), "SELECT ceil(count(*) / 10000.0)::int FROM legacy.customers")
    assert per_table == {"customers": planned_customers, "orders": 3}


def test_cli_status_reads_with_the_reader_role(finalized):
    result = amigo_cli("status", finalized, "--db", "target")
    assert result.returncode == 0, result.stderr
    assert '"status"' in result.stdout


def test_reader_cannot_see_landing_tables(finalized):
    with psycopg.connect(settings.target_read_dsn()) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SELECT count(*) FROM amigo_landing.orders")


def test_reader_cannot_rename_schemas():
    with psycopg.connect(settings.target_read_dsn()) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SET default_transaction_read_only = off")
        conn.commit()
        conn.execute("ALTER SCHEMA app RENAME TO app_hijacked")


def test_a_failed_chunk_is_never_processed_twice():
    """Regression: the claim must be held until the failure is recorded, or another
    worker can run the same chunk in between (fail-fast still claims earlier chunks)."""
    for _ in range(5):
        summary = run_bug("bug7_chunk_boundary_off_by_one.orders.sql")
        seen = [(p.table, p.seq) for p in summary.problems]
        assert len(seen) == len(set(seen)), f"a chunk was processed twice: {seen}"
        assert len(seen) == summary.chunks.get("failed", 0) + summary.chunks.get("error", 0)
