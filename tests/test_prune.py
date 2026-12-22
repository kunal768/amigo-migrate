"""`amigo prune` (issue #6): quarantined rows and chunk ledger rows of finished runs are
deleted after an age; runs still in progress or waiting for approval are never touched."""

import json
import uuid
from datetime import timedelta

import psycopg
import pytest

from amigo import settings
from amigo.cli import main
from amigo.engine import ddl, ledger
from amigo.engine.prune import FINAL_STATUSES, parse_age, prune
from amigo.orchestrator.store import Store

OLD, RECENT = "400 days", "1 hour"
YEAR = timedelta(days=365)


def add_run(conn, status: str, age: str, chunks: int = 3, rejected: int = 2) -> str:
    run_id = f"prune-test-{status}-{uuid.uuid4().hex[:8]}"
    conn.execute(
        """INSERT INTO amigo_meta.runs (run_id, config_path, config_name, mode, target_schema, workers,
                                        transforms, transforms_sha256, status, updated_at)
           VALUES (%s, 'configs/demo.toml', 'demo', 'full', 'app_next', 1, '{}', 'x', %s, now() - %s::interval)""",
        (run_id, status, age))
    for seq in range(chunks):
        conn.execute("INSERT INTO amigo_meta.chunks (run_id, table_name, seq, lo, hi, status) "
                     "VALUES (%s, 'orders', %s, %s, %s, 'done')", (run_id, seq, seq * 10, seq * 10 + 10))
    for key in range(rejected):
        conn.execute("INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason) "
                     "VALUES (%s, 'orders', %s, 'orphan')", (run_id, str(key)))
    return run_id


def counts(conn, run_id: str) -> tuple[int, int, int]:
    q = "SELECT count(*) FROM amigo_meta.{} WHERE run_id = %s"
    return tuple(conn.execute(q.format(t), (run_id,)).fetchone()[0] for t in ("runs", "chunks", "rejected_rows"))


@pytest.fixture
def conn():
    with psycopg.connect(settings.staging_dsn()) as c:
        ddl.ensure_meta(c)
        ledger.ensure_tables(c)
        c.commit()
        yield c
        c.rollback()
        c.execute("DELETE FROM amigo_meta.rejected_rows WHERE run_id LIKE 'prune-test-%'")
        c.execute("DELETE FROM amigo_meta.chunks WHERE run_id LIKE 'prune-test-%'")
        c.execute("DELETE FROM amigo_meta.runs WHERE run_id LIKE 'prune-test-%'")
        c.commit()


def test_old_finished_runs_lose_their_rows_and_keep_their_run_row(conn):
    old = {s: add_run(conn, s, OLD) for s in FINAL_STATUSES}
    conn.commit()
    result = prune(conn, YEAR)
    pruned = {r.run_id: r for r in result.runs}
    for status, run_id in old.items():
        assert counts(conn, run_id) == (1, 0, 0), status
        assert (pruned[run_id].status, pruned[run_id].chunks, pruned[run_id].rejected_rows) == (status, 3, 2)
    assert result.chunks >= 3 * len(old) and not result.dry_run


def test_runs_in_progress_or_waiting_for_approval_are_never_touched(conn):
    keep = [add_run(conn, s, OLD) for s in ("loading", "loaded", "verified")]
    keep += [add_run(conn, "failed", RECENT), add_run(conn, "cut_over", RECENT)]
    conn.commit()
    prune(conn, YEAR)
    assert [counts(conn, r) for r in keep] == [(1, 3, 2)] * len(keep)


def test_a_dry_run_counts_and_deletes_nothing(conn):
    run_id = add_run(conn, "abandoned", OLD, chunks=4, rejected=1)
    conn.commit()
    result = prune(conn, YEAR, dry_run=True)
    assert result.dry_run and any(r.run_id == run_id and (r.chunks, r.rejected_rows) == (4, 1) for r in result.runs)
    assert counts(conn, run_id) == (1, 4, 1)


@pytest.mark.parametrize("text,expected", [("12h", timedelta(hours=12)), ("30d", timedelta(days=30)),
                                           ("4w", timedelta(weeks=4))])
def test_ages(text, expected):
    assert parse_age(text) == expected


@pytest.mark.parametrize("text", ["", "30", "0d", "-1d", "1.5d", "30 days", "1m", "1y"])
def test_bad_ages_are_refused(text):
    with pytest.raises(ValueError, match="invalid age"):
        parse_age(text)


def test_the_command_prunes_and_writes_what_it_deleted_to_the_audit_log(conn, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AMIGO_STATE_DB", str(tmp_path / "state.sqlite"))
    run_id = add_run(conn, "rolled_back", OLD)
    conn.commit()
    args = ["prune", "--older-than", "52w", "--db", "staging"]
    assert main([*args, "--dry-run"]) == 0
    assert "would delete" in capsys.readouterr().err and counts(conn, run_id) == (1, 3, 2)
    assert Store(settings.state_db_path()).audit() == []  # a dry run changes nothing, so it isn't audited
    assert main(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert any(r["run_id"] == run_id for r in out["runs"]) and counts(conn, run_id) == (1, 0, 0)
    entry = Store(settings.state_db_path()).audit()[0]
    assert (entry["user"], entry["role"], entry["action"]) == ("local-cli", "admin", "pruned")
    assert any(r["run_id"] == run_id and r["rejected_rows"] == 2 for r in entry["detail"]["runs"])
    assert main(["prune", "--older-than", "soon", "--db", "staging"]) == 2
