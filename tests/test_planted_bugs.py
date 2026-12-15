"""The M1 gate: the correct transform passes every check, and every planted
bug fails the checks that should catch it, with a report that says where.

Every test first asserts the transform executed without a SQL error: a bug
file with a typo would otherwise "fail the checks" for the wrong reason.
"""

import json

import pytest

from amigo.checker.report import Report
from tests import scale
from tests.conftest import assert_executed, load_and_check, transform_files

# Which checks MUST fail for each planted bug. Others may fail too (a dropped
# customer, for example, also turns that customer's orders into orphans).
PLANTED_BUGS = {
    "bug1_null_email_dropped.customers.sql": {
        "customers.row_count",
        "customers.content_hash",
        "invariant.email_null_or_empty_count",
    },
    "bug2_full_name_truncated.customers.sql": {"customers.content_hash"},
    "bug3_created_at_as_utc.customers.sql": {"customers.content_hash"},
    "bug4_amount_rounded.orders.sql": {"orders.content_hash", "invariant.order_amount_cents_total"},
    "bug5_orphans_loaded.orders.sql": {"invariant.orders_customer_exists", "orders.quarantine", "orders.content_hash"},
    "bug6_orphans_dropped_silently.orders.sql": {"orders.quarantine", "orders.row_count"},
    "bug7_chunk_boundary_off_by_one.orders.sql": {"orders.row_count", "orders.content_hash"},
}


def files_for(bug: str) -> dict:
    table = bug.split(".")[-2]
    return transform_files(**{table: bug})


@pytest.fixture(scope="module")
def correct(cfg, staging_with_landing):
    return load_and_check(cfg, transform_files())


@pytest.fixture(scope="module")
def run_bug(cfg, staging_with_landing):
    """Load and check each planted bug once per module; later tests reuse the report."""
    cache = {}

    def run(bug: str):
        if bug not in cache:
            cache[bug] = load_and_check(cfg, files_for(bug))
        return cache[bug]

    return run


@pytest.fixture(params=sorted(PLANTED_BUGS))
def planted(request, run_bug):
    return request.param, run_bug(request.param)


# ---------------------------------------------------------------- correct


def test_correct_transform_executes(correct):
    assert_executed(correct)


def test_correct_transform_passes_every_check(correct):
    report = assert_executed(correct)
    failed = [(c.name, [f.message for f in c.failures[:3]]) for c in report.failed()]
    assert report.passed, f"correct transform failed: {failed}"
    assert report.checks_passed == report.checks_total


def test_correct_transform_report_covers_everything(correct, cfg):
    report = assert_executed(correct)
    names = {c.name for c in report.checks}
    for table in cfg.tables:
        assert {f"{table.name}.row_count", f"{table.name}.content_hash", f"{table.name}.quarantine"} <= names
    assert {f"invariant.{i.name}" for i in cfg.invariants} <= names
    # Every chunk was compared: 10 customer chunks and 101 order chunks at full size.
    chunks = {c.table: c.chunks_checked for c in report.checks if c.kind == "content_hash"}
    assert chunks == {"customers": scale.chunks("customers"), "orders": scale.chunks("orders")}


def test_correct_transform_quarantines_exactly_the_orphans(correct):
    quarantine = next(c for c in assert_executed(correct).checks if c.name == "orders.quarantine")
    assert quarantine.passed
    # About 0.1% of orders are orphans (988 at full size).
    assert quarantine.source_value == quarantine.target_value == scale.orphans()
    assert 0.0009 * scale.rows("orders") <= quarantine.source_value <= 0.0011 * scale.rows("orders")


def test_report_round_trips_as_json(correct):
    report = assert_executed(correct)
    assert Report.model_validate(json.loads(report.model_dump_json())) == report


# ---------------------------------------------------------------- planted bugs


def test_planted_bug_is_caught(planted):
    bug, outcome = planted
    report = assert_executed(outcome)
    failed = {c.name for c in report.failed()}
    assert not report.passed, f"{bug} passed every check"
    missing = PLANTED_BUGS[bug] - failed
    assert not missing, f"{bug}: expected these checks to fail, but they passed: {missing} (failed: {failed})"


def test_planted_bug_report_says_where(planted):
    """Each failure names its table and key range (chunk checks) or its invariant."""
    bug, outcome = planted
    for check in assert_executed(outcome).failed():
        assert check.failures, f"{bug}: {check.name} failed with no failure detail"
        if check.kind == "invariant":
            assert check.name.startswith("invariant.")
            assert all(check.name.removeprefix("invariant.") in f.message for f in check.failures)
            continue
        assert check.table
        chunk_failures = [f for f in check.failures if f.key_range is not None]
        assert chunk_failures, f"{bug}: {check.name} has no chunk-level failure with a key range"
        for f in chunk_failures:
            assert f.key_range.lo < f.key_range.hi
            assert check.table in f.message


def test_bug2_samples_show_the_truncated_name(run_bug):
    report = assert_executed(run_bug("bug2_full_name_truncated.customers.sql"))
    content = next(c for c in report.checks if c.name == "customers.content_hash")
    samples = [s for f in content.failures for s in f.samples]
    assert samples, "content-hash failures should carry sample rows"
    s = samples[0]
    assert len(s.source["full_name"]) > 50 and len(s.target["full_name"]) <= 50
    assert s.source["full_name"].startswith(s.target["full_name"].split(" ")[0])


def test_bug6_lists_the_unrecorded_orphans(run_bug):
    report = assert_executed(run_bug("bug6_orphans_dropped_silently.orders.sql"))
    quarantine = next(c for c in report.checks if c.name == "orders.quarantine")
    assert not quarantine.passed
    assert quarantine.target_value == 0 and quarantine.source_value > 0
    explained = next(f for f in quarantine.failures if f.key_range is not None)
    assert explained.missing_from_quarantine, "should list orphan keys that were never quarantined"
    assert not explained.wrongly_quarantined


def test_bug7_fails_in_every_order_chunk(run_bug):
    """Skipping the first row of every chunk shows up in every chunk, one row short."""
    report = assert_executed(run_bug("bug7_chunk_boundary_off_by_one.orders.sql"))
    row_count = next(c for c in report.checks if c.name == "orders.row_count")
    assert row_count.chunks_failed == row_count.chunks_checked
    first = next(f for f in row_count.failures if f.key_range is not None)
    assert first.source_value - first.target_value == 1


def test_a_sql_error_is_reported_as_an_error_not_a_caught_bug(cfg, staging_with_landing, tmp_path):
    """Guard the guard: a broken bug file must not pass as 'caught'."""
    broken = tmp_path / "broken.orders.sql"
    broken.write_text("INSERT INTO app_next.orders SELECT nonsense FROM amigo_landing.orders WHERE id >= :lo AND id < :hi")
    outcome = load_and_check(cfg, {**transform_files(), "orders": broken})
    assert outcome.errors and outcome.report is None
    with pytest.raises(AssertionError, match="SQL error"):
        assert_executed(outcome)
