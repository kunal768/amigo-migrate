"""The M1 gate: the correct transform passes every check, and every planted
bug fails the checks that should catch it, with a report that says where."""

import json

import pytest

from amigo.checker.report import Report
from tests.conftest import load_and_check, transform_files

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


def test_correct_transform_passes_every_check(correct):
    report = correct.report
    failed = [(c.name, [f.message for f in c.failures[:3]]) for c in report.failed()]
    assert report.passed, f"correct transform failed: {failed}"
    assert report.checks_passed == report.checks_total


def test_correct_transform_report_covers_everything(correct, cfg):
    names = {c.name for c in correct.report.checks}
    for table in cfg.tables:
        assert {f"{table.name}.row_count", f"{table.name}.content_hash", f"{table.name}.quarantine"} <= names
    assert {f"invariant.{i.name}" for i in cfg.invariants} <= names
    # Every chunk was compared: about 10 customer chunks and 100 order chunks.
    chunks = {c.table: c.chunks_checked for c in correct.report.checks if c.kind == "content_hash"}
    assert chunks["customers"] >= 9 and chunks["orders"] >= 99


def test_correct_transform_quarantines_exactly_the_orphans(correct):
    quarantine = next(c for c in correct.report.checks if c.name == "orders.quarantine")
    assert quarantine.passed
    assert 900 <= quarantine.source_value == quarantine.target_value <= 1100


def test_report_round_trips_as_json(correct):
    raw = correct.report.model_dump_json()
    assert Report.model_validate(json.loads(raw)) == correct.report


# ---------------------------------------------------------------- planted bugs


def test_planted_bug_is_caught(planted):
    bug, outcome = planted
    failed = {c.name for c in outcome.report.failed()}
    assert not outcome.report.passed, f"{bug} passed every check"
    missing = PLANTED_BUGS[bug] - failed
    assert not missing, f"{bug}: expected these checks to fail, but they passed: {missing} (failed: {failed})"


def test_planted_bug_report_says_where(planted):
    """Each failure names its table and key range (chunk checks) or its invariant."""
    bug, outcome = planted
    for check in outcome.report.failed():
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
    report = run_bug("bug2_full_name_truncated.customers.sql").report
    content = next(c for c in report.checks if c.name == "customers.content_hash")
    samples = [s for f in content.failures for s in f.samples]
    assert samples, "content-hash failures should carry sample rows"
    s = samples[0]
    assert len(s.source["full_name"]) > 50 and len(s.target["full_name"]) <= 50
    assert s.source["full_name"].startswith(s.target["full_name"].split(" ")[0])


def test_bug6_lists_the_unrecorded_orphans(run_bug):
    report = run_bug("bug6_orphans_dropped_silently.orders.sql").report
    quarantine = next(c for c in report.checks if c.name == "orders.quarantine")
    assert not quarantine.passed
    assert quarantine.target_value == 0 and quarantine.source_value > 0
    explained = next(f for f in quarantine.failures if f.key_range is not None)
    assert explained.missing_from_quarantine, "should list orphan keys that were never quarantined"
    assert not explained.wrongly_quarantined
