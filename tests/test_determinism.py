"""Identical runs produce byte-identical feedback, whatever the workers' timing."""

import psycopg
import pytest

from amigo import settings
from amigo.engine.runner import load
from amigo.orchestrator import feedback
from amigo.orchestrator.feedback import Exposure, Masker
from tests.conftest import transform_files

CONFIG = settings.REPO_ROOT / "configs" / "demo.toml"
TABLES = ["customers", "orders"]


def feedback_for(cfg, bug: str, mode: str, policy: str) -> tuple[str, int]:
    table = bug.split(".")[-2]
    transforms = {t: p.read_text() for t, p in transform_files(**{table: bug}).items()}
    summary = load(CONFIG, transforms, db="staging", mode=mode, workers=4)
    assert summary.status == "failed"
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        cur = conn.execute("SELECT table_name, seq, lo, hi, status, error, failure FROM amigo_meta.chunks "
                           "WHERE run_id = %s AND status IN ('failed', 'error')", (summary.run_id,))
        rows = [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]
    findings = feedback.findings_from_ledger(rows, TABLES, first_only=True)
    exposure = Exposure(policy, cfg, Masker(b"fixed-test-secret"))  # masked: a fixed key, as one run would have
    return feedback.render_feedback(findings, exposure, 2, TABLES, first_failure_only=True), len(rows)


@pytest.mark.parametrize("bug, mode", [
    ("bug4_amount_rounded.orders.sql", "sample"),
    ("bug7_chunk_boundary_off_by_one.orders.sql", "full"),
    ("bug2_full_name_truncated.customers.sql", "full"),
])
@pytest.mark.parametrize("policy", ["raw", "masked"])
def test_identical_runs_give_byte_identical_feedback(cfg, bug, mode, policy):
    texts, failed_counts = set(), []
    for _ in range(3):
        text, failed = feedback_for(cfg, bug, mode, policy)
        texts.add(text)
        failed_counts.append(failed)
    assert len(texts) == 1, f"feedback differed between identical runs ({failed_counts} failed chunks recorded)"
    assert "first failing chunk" in texts.pop()


def test_the_first_failing_chunk_is_always_the_lowest_sequence(cfg):
    """Every chunk before the first failure ran, so it is always the same chunk."""
    firsts = set()
    for _ in range(3):
        summary = load(CONFIG, {t: p.read_text() for t, p in
                                transform_files(orders="bug7_chunk_boundary_off_by_one.orders.sql").items()},
                       db="staging", mode="full", workers=4)
        with psycopg.connect(settings.staging_read_dsn()) as conn:
            first = conn.execute("SELECT min(seq) FROM amigo_meta.chunks WHERE run_id = %s AND table_name = 'orders' "
                                 "AND status = 'failed'", (summary.run_id,)).fetchone()[0]
            not_run_below = conn.execute("SELECT count(*) FROM amigo_meta.chunks WHERE run_id = %s "
                                         "AND table_name = 'orders' AND seq < %s AND status = 'pending'",
                                         (summary.run_id, first)).fetchone()[0]
        firsts.add(first)
        assert not_run_below == 0
    assert firsts == {0}
