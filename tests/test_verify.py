"""Verify mode (issue #1): the checker on its own, against a target that another tool loaded.

Each transform is loaded "by hand" into staging's app_next, then verify mode checks it
through read-only connections and must reach the same verdicts as the pipeline's own check.
"""

import os

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from amigo import settings
from amigo.checker.verify import Quarantine, VerifyRefused, verify
from amigo.cli import main
from tests.conftest import assert_executed, load_and_check, transform_files
from tests.test_planted_bugs import PLANTED_BUGS, files_for

REJECTED = "amigo_meta.rejected_rows"
WITH_REJECTED = Quarantine(REJECTED)


def verdicts(report) -> dict[str, tuple[bool, int | None]]:
    return {c.name: (c.passed, c.chunks_failed) for c in report.checks}


def run_verify(cfg, quarantine=WITH_REJECTED, schema="app_next", target=None):
    return verify(cfg, settings.source_dsn(), target or settings.staging_read_dsn(), schema, quarantine)


def as_superuser(dsn: str) -> str:
    return make_conninfo(dsn, user="postgres", password=os.environ["POSTGRES_PASSWORD"])


@pytest.fixture(scope="module")
def correct(cfg, staging_with_landing):
    outcome = load_and_check(cfg, transform_files())
    assert assert_executed(outcome).passed
    return outcome


# ------------------------------------------------------------ verdicts


def test_a_correct_load_passes_with_and_without_a_run_filter(cfg, correct):
    for quarantine in (Quarantine(REJECTED), Quarantine(REJECTED, run_id=correct.run_id)):
        report = run_verify(cfg, quarantine)
        assert report.passed, [c.name for c in report.failed()]
        assert report.target_schema == "app_next" and report.checks_total == correct.report.checks_total


def test_a_run_filter_that_matches_nothing_counts_nothing_as_quarantined(cfg, correct):
    report = run_verify(cfg, Quarantine(REJECTED, run_id="another-run"))
    assert {c.name for c in report.failed()} == {"orders.row_count", "orders.quarantine"}


def test_without_a_quarantine_table_rows_that_must_be_set_aside_count_as_dropped(cfg, correct):
    report = run_verify(cfg, Quarantine())
    assert {c.name for c in report.failed()} == {"orders.row_count", "orders.quarantine"}
    quarantine = next(c for c in report.checks if c.name == "orders.quarantine")
    assert quarantine.failures[0].missing_from_quarantine  # names the orphan keys that were expected


# ------------------------------------------------------------ read-only, enforced by the database


def test_a_target_role_that_can_write_is_refused(cfg, correct):
    with pytest.raises(VerifyRefused, match="target: role amigo_writer is not read-only"):
        run_verify(cfg, target=settings.staging_dsn())


def test_a_superuser_is_refused_on_either_side(cfg, correct):
    with pytest.raises(VerifyRefused, match="source: role postgres is a superuser"):
        verify(cfg, as_superuser(settings.source_dsn()), settings.staging_read_dsn(), "app_next")
    with pytest.raises(VerifyRefused, match="target: role postgres is a superuser"):
        run_verify(cfg, target=as_superuser(settings.staging_read_dsn()))


def test_the_reader_roles_cannot_write_even_with_read_only_turned_off():
    """What the privilege check relies on: the grants refuse a write, not just the session flag."""
    with psycopg.connect(settings.staging_read_dsn(), autocommit=True) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM app_next.customers WHERE false")


# ------------------------------------------------------------ plain errors before any check


def test_a_missing_table_or_bad_names_are_refused_before_checking(cfg, correct):
    with pytest.raises(VerifyRefused, match=r"no table app\.customers, app\.orders|no table"):
        run_verify(cfg, schema="no_such_schema")
    with pytest.raises(VerifyRefused, match="invalid schema name"):
        run_verify(cfg, schema="app_next; DROP TABLE x")
    with pytest.raises(VerifyRefused, match="must be schema.table"):
        run_verify(cfg, Quarantine("rejected_rows"))
    with pytest.raises(VerifyRefused, match="can't read table_name, source_key, run_id from amigo_meta.runs"):
        run_verify(cfg, Quarantine("amigo_meta.runs", run_id="x"))


# ------------------------------------------------------------ the command


def test_command_exit_codes_and_report_file(cfg, correct, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("AMIGO_TEST_TARGET", settings.staging_read_dsn())
    args = ["verify", "--config", "configs/demo.toml", "--schema", "app_next", "--target-env", "AMIGO_TEST_TARGET"]
    out = tmp_path / "report.json"
    assert main([*args, "--quarantine-table", REJECTED, "--output", str(out)]) == 0
    assert '"passed": true' in out.read_text() and "13/13 checks passed" in capsys.readouterr().err
    assert main(args) == 1
    assert "failed: orders.row_count" in capsys.readouterr().err
    monkeypatch.setenv("AMIGO_TEST_TARGET", settings.staging_dsn())
    assert main(args) == 2
    assert "refused" in capsys.readouterr().err
    monkeypatch.delenv("AMIGO_TEST_TARGET")
    assert main(args) == 2
    assert "AMIGO_TEST_TARGET is not set" in capsys.readouterr().err


# ------------------------------------------------------------ planted bugs (last: each reloads app_next)


@pytest.mark.parametrize("bug", sorted(PLANTED_BUGS))
def test_each_planted_bug_loaded_by_hand_is_reported_like_the_pipeline_does(cfg, staging_with_landing, bug):
    outcome = load_and_check(cfg, files_for(bug))
    pipeline = assert_executed(outcome)
    report = run_verify(cfg)
    failed = {c.name for c in report.failed()}
    assert PLANTED_BUGS[bug] <= failed, f"{bug}: missed {PLANTED_BUGS[bug] - failed}"
    assert verdicts(report) == verdicts(pipeline)
    for check in report.failed():
        if check.kind == "content_hash":
            assert check.failures[0].samples, f"{check.name}: no sample rows for the failing chunk"


# ------------------------------------------------------------ a quarantine rule that comes out NULL


def test_rows_whose_quarantine_rule_is_null_are_expected_loaded(staging_with_landing, tmp_path):
    """A NULL rule means "load the row" (docs/config.md). Before the coalesce in checker/queries.py such
    rows counted as neither loaded nor quarantined, and a correct transform failed content_hash."""
    from amigo.checker.config import load_config
    from tests import null_rule

    cfg = load_config(null_rule.write_config(tmp_path))
    with psycopg.connect(settings.source_dsn()) as src:  # the rule really is NULL for some orders
        null_rows = src.execute(f"SELECT count(*) FROM legacy.orders s WHERE ({null_rule.NULL_RULE}) IS NULL").fetchone()[0]
    assert null_rows > 0
    report = assert_executed(load_and_check(cfg, null_rule.files()))
    assert report.passed, [c.name for c in report.failed()]
    assert run_verify(cfg).passed


def test_quarantining_the_rows_of_a_null_rule_is_caught(staging_with_landing, tmp_path):
    from amigo.checker.config import load_config
    from tests import null_rule

    cfg = load_config(null_rule.write_config(tmp_path))
    pipeline = assert_executed(load_and_check(cfg, null_rule.files(null_rule.bug_file(tmp_path))))
    failed = {c.name for c in pipeline.failed()}
    assert {"orders.quarantine", "orders.content_hash"} <= failed, failed
    quarantine = next(c for c in pipeline.failed() if c.name == "orders.quarantine")
    assert quarantine.failures[0].wrongly_quarantined  # names the orders that should have loaded
    assert verdicts(run_verify(cfg)) == verdicts(pipeline)
