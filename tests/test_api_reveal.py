"""Revealing raw values of tagged columns (issue #11): off by default, granted to roles by an admin,
one sample row at a time, and every reveal audited. No other response changes."""

import json
import subprocess
import sys

import psycopg

from amigo import settings
from amigo.checker.config import load_config
from tests.test_api import USERS, env, fenced, start, target, wait_for  # noqa: F401  (fixtures)

TAGGED = ("email", "phone")


def start_failing_run(e) -> dict:
    """A dry run whose first attempt drops customers with a NULL email, so customers samples fail."""
    e.script += [fenced("bug1_null_email_dropped.customers.sql"), fenced()]
    return wait_for(e, start(e, dry_run=True)["id"], {"SAMPLE_PASSED", "FAILED"})


def a_tagged_sample(run: dict) -> tuple[str, int, str, dict]:
    """(engine run, chunk seq, check, sample) for a failed customers sample, read straight from the ledger."""
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        rows = conn.execute("SELECT run_id, seq, failure FROM amigo_meta.chunks WHERE run_id = ANY(%s) "
                            "AND table_name = 'customers' AND failure IS NOT NULL ORDER BY run_id, seq",
                            (run["sample_run_ids"],)).fetchall()
    for engine_run_id, seq, failure in rows:
        for check, f in failure.items():
            for s in f.get("samples") or []:
                if any(isinstance((s.get(side) or {}).get(c), str) for side in ("source", "target") for c in TAGGED):
                    return engine_run_id, seq, check, s
    raise AssertionError("no failed customers sample with a tagged value")


def grant(e, roles: list[str], who="ada"):
    return e.client.put("/api/admin/settings", json={"reveal_roles": roles}, headers=e.as_(who))


def reveal(e, run_id, user, **body):
    return e.client.post(f"/api/runs/{run_id}/reveal", json=body, headers=e.as_(user))


def test_nobody_can_reveal_until_an_admin_allows_a_role(env, target):  # noqa: F811
    run = start_failing_run(env)
    engine_run_id, seq, check, s = a_tagged_sample(run)
    body = {"engine_run_id": engine_run_id, "seq": seq, "check": check, "key": s["key"]}
    assert env.client.get("/api/admin/settings", headers=env.as_("ada")).json()["reveal_roles"] == []
    for user in USERS:  # admins included: by default nobody can
        assert env.client.get("/api/me", headers=env.as_(user)).json()["can_reveal"] is False
        r = reveal(env, run["id"], user, **body)
        assert r.status_code == 403 and "allowed to reveal" in r.json()["detail"]
    denied = [a for a in env.app.state.store.audit() if a["action"] == "denied" and a["detail"].get("permission") == "reveal"]
    assert len(denied) == len(USERS) and {a["run_id"] for a in denied} == {run["id"]}
    assert not [a for a in env.app.state.store.audit() if a["action"] == "revealed"]


def test_an_allowed_role_reveals_one_sample_row_and_the_reveal_is_audited(env, target):  # noqa: F811
    run = start_failing_run(env)
    engine_run_id, seq, check, s = a_tagged_sample(run)
    r = grant(env, ["approver"])
    assert r.status_code == 200 and r.json()["reveal_roles"] == ["approver"]
    change = next(a for a in env.app.state.store.audit() if a["action"] == "settings_changed")
    assert change["user"] == "ada" and change["detail"] == {"reveal_roles": {"from": [], "to": ["approver"]}}
    assert env.client.get("/api/me", headers=env.as_("april")).json()["can_reveal"] is True
    assert env.client.get("/api/me", headers=env.as_("ada")).json()["can_reveal"] is False  # admin isn't approver
    events_before = len(env.app.state.store.events(run["id"]))

    r = reveal(env, run["id"], "april", engine_run_id=engine_run_id, seq=seq, check=check, key=s["key"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["key"] == s["key"] and out["table"] == "customers" and out["columns"] == sorted(TAGGED)
    for side in ("source", "target"):
        expected = None if s.get(side) is None else {c: s[side][c] for c in TAGGED if c in s[side]}
        assert out[side] == expected  # the raw values the checker saw, and only the tagged columns

    (entry,) = [a for a in env.app.state.store.audit() if a["action"] == "revealed"]
    assert (entry["user"], entry["role"], entry["run_id"]) == ("april", "approver", run["id"])
    assert entry["detail"] == {"table": "customers", "columns": sorted(TAGGED), "key": s["key"], "check": check,
                               "engine_run_id": engine_run_id, "seq": seq}
    raw = [v for side in ("source", "target") for v in (out[side] or {}).values() if isinstance(v, str) and len(v) >= 4]
    audit_text = env.client.get("/api/audit", headers=env.as_("ada")).text
    assert not [v for v in raw if v in audit_text or json.dumps(v)[1:-1] in audit_text]  # names, never values
    # Nothing about the run changes: no event, so nothing can reach a model.
    assert len(env.app.state.store.events(run["id"])) == events_before

    one = reveal(env, run["id"], "april", engine_run_id=engine_run_id, seq=seq, check=check, key=s["key"], column="email")
    assert one.status_code == 200 and one.json()["columns"] == ["email"]
    assert set(one.json()["source"] or {}) <= {"email"} and set(one.json()["target"] or {}) <= {"email"}


def test_granting_reveal_changes_no_other_response(env, target):  # noqa: F811
    assert grant(env, ["viewer", "approver"]).status_code == 200
    run = start_failing_run(env)
    _, _, _, s = a_tagged_sample(run)
    raw = [v for side in ("source", "target") for c in TAGGED
           if isinstance(v := (s.get(side) or {}).get(c), str) and len(v.strip()) >= 4]
    assert raw
    paths = ["/api/runs", f"/api/runs/{run['id']}", f"/api/runs/{run['id']}/chunks", f"/api/runs/{run['id']}/report",
             "/api/audit"]
    for p in paths:
        body = env.client.get(p, headers=env.as_("vera")).text
        assert not [v for v in raw if v in body or json.dumps(v)[1:-1] in body], p


def test_reveal_refuses_what_it_cannot_find_or_need_not_show(env, target):  # noqa: F811
    grant(env, ["approver"])
    run = start_failing_run(env)
    engine_run_id, seq, check, s = a_tagged_sample(run)
    base = {"engine_run_id": engine_run_id, "seq": seq, "check": check, "key": s["key"]}
    assert reveal(env, run["id"], "april", **(base | {"column": "full_name"})).status_code == 400  # untagged: already shown
    assert reveal(env, run["id"], "april", **(base | {"key": -1})).status_code == 404
    assert reveal(env, run["id"], "april", **(base | {"engine_run_id": "load-not-this-run"})).status_code == 404
    assert reveal(env, run["id"], "april", **(base | {"check": "customers.nope"})).status_code == 404
    assert reveal(env, run["id"], "april", **{k: v for k, v in base.items() if k != "seq"}).status_code == 400
    assert reveal(env, "mig-nope", "april", **base).status_code == 404
    # A dry run has no final report to reveal from.
    assert reveal(env, run["id"], "april", check=check, key=s["key"]).status_code == 404


def test_reveal_roles_must_be_real_roles_and_only_an_admin_sets_them(env):  # noqa: F811
    assert grant(env, ["root"]).status_code == 400
    assert grant(env, ["approver"], who="april").status_code == 403
    r = env.client.put("/api/admin/settings", json={}, headers=env.as_("ada"))
    assert r.status_code == 400
    # The separation-of-duties switch still works on its own and leaves reveal_roles alone.
    grant(env, ["operator"])
    r = env.client.put("/api/admin/settings", json={"separation_of_duties": False}, headers=env.as_("ada"))
    assert r.json() == {"separation_of_duties": False, "reveal_roles": ["operator"],
                        "profile_top_values": False}


def test_a_verification_sample_can_be_revealed_the_same_way(env):  # noqa: F811
    store = env.app.state.store
    cfg = load_config(env.configs / "demo.toml")
    sample = {"key": 42, "source": {"email": "ana.lopez@example.test", "full_name": "Ana López"},
              "target": {"email": None, "full_name": "Ana López"}}
    report = {"config_name": cfg.name, "run_id": "verify", "target_schema": "app", "passed": False,
              "checks_passed": 0, "checks_total": 1, "started_at": "2026-12-22T00:00:00Z",
              "finished_at": "2026-12-22T00:00:01Z",
              "checks": [{"name": "customers.content_hash", "kind": "content_hash", "table": "customers",
                          "passed": False, "failures": [{"key_range": {"lo": 0, "hi": 100}, "message": "differs",
                                                         "samples": [sample]}]}]}
    store.create_verification(id="ver-test", state="FAILED", config_path=str(env.configs / "demo.toml"), db="staging",
                              target_schema="app", started_by="oscar", snapshot=cfg.model_dump(mode="json"),
                              report=report)
    detail = env.client.get("/api/verifications/ver-test", headers=env.as_("vera")).text
    assert "ana.lopez@example.test" not in detail
    url, body = "/api/verifications/ver-test/reveal", {"check": "customers.content_hash", "key": 42}
    assert env.client.post(url, json=body, headers=env.as_("vera")).status_code == 403
    grant(env, ["viewer"])
    r = env.client.post(url, json=body, headers=env.as_("vera"))
    assert r.status_code == 200 and r.json()["source"] == {"email": "ana.lopez@example.test"}
    assert r.json()["target"] == {"email": None}
    entry = next(a for a in store.audit() if a["action"] == "revealed")
    assert entry["user"] == "vera" and entry["detail"]["verification"] == "ver-test" and entry["run_id"] is None


def test_the_admin_cli_sets_reveal_roles(tmp_path):
    env_vars = {"AMIGO_STATE_DB": str(tmp_path / "state.sqlite")}
    run = lambda *a: subprocess.run([sys.executable, "-m", "amigo.cli", "admin", "settings", *a], capture_output=True,
                                    text=True, check=False, env={**__import__("os").environ, **env_vars})
    assert "reveal-roles: none" in run().stdout
    assert "reveal-roles: operator, approver" in run("--reveal-roles", "approver,operator").stdout
    bad = run("--reveal-roles", "root")
    assert bad.returncode == 2 and "reveal_roles must be" in bad.stderr
    assert "reveal-roles: none" in run("--reveal-roles", "none").stdout
