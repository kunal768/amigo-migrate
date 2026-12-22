"""The Go checker (checker-go/, issue #10) and the Python checker must agree.

Each case loads transforms into staging's app_next (the correct ones, then each planted bug), runs the
Python checker, then runs the Go binary on the same data, and compares the two reports check by check:
verdicts, counts, hashes, failing ranges, messages, sample rows and quarantine key lists. Needs Go to
build the binary; skipped without it (CI installs it)."""

import json
import os
import shutil
import subprocess

import pytest

from amigo import settings
from tests.conftest import load_and_check, transform_files

REPO = settings.REPO_ROOT
GO_DIR = REPO / "checker-go"
BUGS = sorted(p.name for p in (REPO / "tests" / "planted_bugs").glob("bug*.sql"))

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs Go to build checker-go (CI has it)")


@pytest.fixture(scope="module")
def binary(tmp_path_factory):
    out = tmp_path_factory.mktemp("go") / "amigo-check"
    subprocess.run(["go", "build", "-o", str(out), "."], cwd=GO_DIR, check=True, capture_output=True,
                   env={**os.environ, "CGO_ENABLED": "0"}, timeout=600)
    return out


def go_report(binary, run_id: str, config=REPO / "configs" / "demo.toml") -> tuple[int, dict]:
    env = {**os.environ, "AMIGO_GO_SRC": settings.source_dsn(), "AMIGO_GO_TGT": settings.staging_read_dsn()}
    proc = subprocess.run([str(binary), "--config", str(config), "--schema", "app_next",
                           "--source-env", "AMIGO_GO_SRC", "--target-env", "AMIGO_GO_TGT",
                           "--quarantine-table", "amigo_meta.rejected_rows", "--run-id", run_id],
                          capture_output=True, text=True, env=env, check=False, timeout=600)
    assert proc.returncode in (0, 1), proc.stderr
    return proc.returncode, json.loads(proc.stdout)


def comparable(check: dict) -> dict:
    """Everything that must match; timestamps and Go's `implementation` field don't."""
    def value(v):
        return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else v

    failures = [{
        "key_range": f["key_range"], "message": f["message"],
        "source_value": value(f["source_value"]), "target_value": value(f["target_value"]),
        "samples": [{"key": s["key"],
                     "source": None if s["source"] is None else {k: value(v) for k, v in s["source"].items()},
                     "target": None if s["target"] is None else {k: value(v) for k, v in s["target"].items()}}
                    for s in f.get("samples") or []],
        "missing_from_quarantine": f.get("missing_from_quarantine") or [],
        "wrongly_quarantined": f.get("wrongly_quarantined") or [],
    } for f in check["failures"]]
    keys = ("name", "kind", "table", "description", "passed", "chunks_checked", "chunks_failed", "failures_not_shown")
    return {**{k: check.get(k) for k in keys}, "source_value": value(check["source_value"]),
            "target_value": value(check["target_value"]), "failures": failures}


@pytest.mark.parametrize("bug", [None, *BUGS])
def test_go_and_python_checkers_agree(binary, cfg, bug):
    table = bug.split(".")[-2] if bug else None
    files = transform_files(**({table: bug} if bug else {}))
    outcome = load_and_check(cfg, files)
    assert not outcome.errors, outcome.errors
    python = outcome.report.model_dump(mode="json")
    code, go = go_report(binary, outcome.run_id)

    assert go["implementation"] == "go" and go["run_id"] == outcome.run_id
    assert (code == 0) == python["passed"] == go["passed"]
    assert (go["checks_passed"], go["checks_total"]) == (python["checks_passed"], python["checks_total"])
    assert [c["name"] for c in go["checks"]] == [c["name"] for c in python["checks"]]
    for p, g in zip(python["checks"], go["checks"], strict=True):
        assert comparable(g) == comparable(p), p["name"]
    if bug:
        assert not go["passed"]  # every planted bug is caught by both


def assert_reports_match(python: dict, go: dict) -> None:
    assert (go["passed"], go["checks_passed"], go["checks_total"]) == (
        python["passed"], python["checks_passed"], python["checks_total"])
    for p, g in zip(python["checks"], go["checks"], strict=True):
        assert comparable(g) == comparable(p), p["name"]


@pytest.mark.parametrize("bug", [False, True], ids=["loaded", "quarantined"])
def test_a_null_quarantine_rule_means_load_in_both_checkers(binary, tmp_path, bug):
    """tests/null_rule.py: a rule that is NULL for some orders. Loading them passes in both checkers;
    quarantining them fails in both, with the same report."""
    from amigo.checker.config import load_config
    from tests import null_rule

    config = null_rule.write_config(tmp_path)
    outcome = load_and_check(load_config(config), null_rule.files(null_rule.bug_file(tmp_path) if bug else None))
    assert not outcome.errors, outcome.errors
    python = outcome.report.model_dump(mode="json")
    code, go = go_report(binary, outcome.run_id, config)
    assert python["passed"] is (not bug) and (code == 0) is (not bug)
    assert_reports_match(python, go)


def test_go_checker_refuses_a_role_that_can_write(binary):
    env = {**os.environ, "AMIGO_GO_SRC": settings.source_dsn(), "AMIGO_GO_TGT": settings.staging_dsn()}
    proc = subprocess.run([str(binary), "--config", str(REPO / "configs" / "demo.toml"), "--schema", "app_next",
                           "--source-env", "AMIGO_GO_SRC", "--target-env", "AMIGO_GO_TGT"],
                          capture_output=True, text=True, env=env, check=False, timeout=120)
    assert proc.returncode == 2 and "is not read-only" in proc.stderr


def test_go_checker_refuses_a_mongodb_config(binary):
    proc = subprocess.run([str(binary), "--config", str(REPO / "configs" / "shop_mongo.toml"), "--schema", "shop_next"],
                          capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 2 and "Postgres sources only" in proc.stderr
