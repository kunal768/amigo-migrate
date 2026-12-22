"""Verify mode through the API (issue #1): start, watch the chunks, read the report.

Transforms are loaded by hand into staging's app_next; the API checks them on the
server's read connections. No approval or cutover exists for a verification."""

import json
import re
import time

from amigo import settings
from amigo.checker.verify import Quarantine, verify
from tests.conftest import assert_executed, load_and_check, transform_files
from tests.test_api import USERS, env  # noqa: F401  (the env fixture)
from tests.test_planted_bugs import files_for

REJECTED = "amigo_meta.rejected_rows"
BODY = {"config": "demo", "db": "staging", "target_schema": "app_next", "quarantine_table": REJECTED}


def start(e, **overrides) -> str:
    r = e.client.post("/api/verifications", json={**BODY, **overrides}, headers=e.as_("oscar"))
    assert r.status_code == 202, r.text
    return r.json()["id"]


def wait(e, ver_id: str, timeout: float = 120) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = e.client.get(f"/api/verifications/{ver_id}", headers=e.as_("vera")).json()
        if v["state"] in ("PASSED", "FAILED", "ERROR") and ver_id not in e.app.state.worker.active:
            return v
        time.sleep(0.2)
    raise AssertionError(f"{ver_id} never finished; last {v['state']}")


def test_a_correct_load_passes_and_every_chunk_is_shown(env, cfg, staging_with_landing):  # noqa: F811
    assert assert_executed(load_and_check(cfg, transform_files())).passed
    ver_id = start(env)
    v = wait(env, ver_id)
    assert v["state"] == "PASSED" and v["checks_passed"] == v["checks_total"] and v["report"]["passed"]
    assert [t["table"] for t in v["tables"]] == [t.name for t in cfg.tables]
    assert all(c["status"] == "done" for t in v["tables"] for c in t["chunks"])
    assert v["started_by"] == "oscar" and v["config"] == "demo" and not v["interrupted"]
    listed = env.client.get("/api/verifications", headers=env.as_("vera")).json()
    assert listed[0]["id"] == ver_id and "report" not in listed[0]
    entry = next(a for a in env.app.state.store.audit() if a["action"] == "verify_started")
    assert (entry["user"], entry["role"], entry["run_id"]) == ("oscar", "operator", ver_id)


def test_a_planted_bug_fails_with_failed_chunks_and_no_raw_tagged_values(env, cfg, staging_with_landing):  # noqa: F811
    assert_executed(load_and_check(cfg, files_for("bug1_null_email_dropped.customers.sql")))
    v = wait(env, start(env))
    assert v["state"] == "FAILED"
    failed = {ch["name"] for ch in v["report"]["checks"] if not ch["passed"]}
    assert {"customers.row_count", "customers.content_hash"} <= failed
    customers = next(t for t in v["tables"] if t["table"] == "customers")
    assert any(c["status"] == "failed" and "row_count" in c["failed"] for c in customers["chunks"])
    assert v["sensitive_columns"]["customers"] == ["email", "phone"]

    # The raw tagged values in the report, from the checker itself (never through the API).
    direct = verify(cfg, settings.source_dsn(), settings.staging_read_dsn(), "app_next", Quarantine(REJECTED))
    raw = {val for c in direct.checks for f in c.failures for s in f.samples for side in (s.source, s.target)
           for col in ("email", "phone") if isinstance(val := (side or {}).get(col), str) and len(val.strip()) >= 4}
    assert raw, "the failing samples should contain tagged values to hide"
    bodies = [env.client.get(p, headers=env.as_(user)).text
              for p in ("/api/verifications", f"/api/verifications/{v['id']}") for user in USERS]
    for body in bodies:
        leaked = [x for x in raw if x in body or json.dumps(x)[1:-1] in body]
        assert not leaked, leaked[:3]
    assert re.search(r"\[\d+ chars: ", bodies[-1]), "tagged values should appear as descriptions"


def test_a_target_that_doesnt_match_ends_with_a_plain_error(env):  # noqa: F811
    v = wait(env, start(env, target_schema="no_such_schema"))
    assert v["state"] == "ERROR" and v["error"].startswith("refused: target: no table no_such_schema.")
    assert v["report"] is None and v["tables"] == []


def test_bad_requests_are_refused_before_anything_runs(env):  # noqa: F811
    for bad in ({"db": "source"}, {"target_schema": "app; drop"}, {"quarantine_table": "rejected"},
                {"config": "models"}, {"config": "../demo"}):
        r = env.client.post("/api/verifications", json={**BODY, **bad}, headers=env.as_("oscar"))
        assert r.status_code in (404, 422), (bad, r.status_code)
    assert env.client.get("/api/verifications/ver-nope", headers=env.as_("vera")).status_code == 404
    assert env.app.state.store.list_verifications() == []


def test_an_orchestrated_run_id_means_the_rows_its_load_quarantined(env, cfg, staging_with_landing):  # noqa: F811
    """The quarantine table holds an orchestrated run's rows under its load's engine run id; Verify takes the
    run id people see (mig-...) and looks that up."""
    import psycopg

    assert assert_executed(load_and_check(cfg, transform_files())).passed
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        [(load_id,)] = conn.execute(f"SELECT DISTINCT run_id FROM {REJECTED}").fetchall()
    store = env.app.state.store
    store.create_run(id="mig-verifyme", state="DONE", config_path="configs/demo.toml", task_path="tasks/demo.md",
                     endpoint="stub", locality="internal", policy="masked", use_tools=1, max_attempts=1,
                     budgets={}, load_run_id=load_id)
    store.create_run(id="mig-noload", state="FAILED", config_path="configs/demo.toml", task_path="tasks/demo.md",
                     endpoint="stub", locality="internal", policy="masked", use_tools=1, max_attempts=1, budgets={})

    v = wait(env, start(env, run_id="mig-verifyme"))
    assert v["state"] == "PASSED", v.get("error")
    assert store.get_verification(v["id"])["quarantine_run_id"] == load_id
    for bad in ("mig-nope", "mig-noload"):
        r = env.client.post("/api/verifications", json={**BODY, "run_id": bad}, headers=env.as_("oscar"))
        assert r.status_code == 422, (bad, r.text)
