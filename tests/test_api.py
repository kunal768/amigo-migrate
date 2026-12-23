"""The M4 API: permissions, sessions and CSRF, login protection, decisions,
SSE, data visibility for people, config snapshots, admin edits, same origin."""

import json
import re
import sqlite3
import threading
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from amigo import settings
from amigo.api.app import create_app
from amigo.auth import AuthStore
from amigo.models import Completion
from amigo.models.fake import FakeModelClient
from amigo.orchestrator.runner import RunOptions, RunRefused
from tests import scale
from tests.approved import approve
from tests.test_orchestrator import live_app_fingerprint, reset_target

REPO = settings.REPO_ROOT
BUGS = REPO / "tests" / "planted_bugs"
USERS = {
    "ada": ["admin"],
    "oscar": ["operator"],
    "april": ["approver"],
    "vera": ["viewer"],
    "solo": ["operator", "approver"],
}
PASSWORD = "correct horse battery"


def fenced(customers="correct.customers.sql", orders="correct.orders.sql") -> Completion:
    files = {"customers": BUGS / customers, "orders": BUGS / orders}
    return Completion(text="\n".join(f"```sql\n-- table: {t}\n{p.read_text()}\n```" for t, p in files.items()),
                      input_tokens=2000, output_tokens=400, latency_s=0.3)


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tmp_path):
    """An app on a private state DB, private copies of configs/ (so admin edits don't
    touch the repo), and a scripted fake model."""
    configs = tmp_path / "configs"
    configs.mkdir()
    for name in ("demo.toml", "demo_untagged.toml", "models.toml"):
        text = (REPO / "configs" / name).read_text().replace('"../seed/', f'"{REPO}/seed/')
        (configs / name).write_text(text)
    script: list = []
    fake = FakeModelClient(script)
    clock = Clock()
    app = create_app(state_db=tmp_path / "state.sqlite", models_path=configs / "models.toml",
                     client_factory=lambda ep: fake, configs_dir=configs, tasks_dir=REPO / "tasks",
                     ui_dist=tmp_path / "no-ui", clock=clock)
    auth: AuthStore = app.state.auth
    for name in ("demo", "demo_untagged"):  # approved by an approver, as `amigo contract approve` records it
        approve(app.state.store, configs / f"{name}.toml", REPO / "tasks" / "demo.md")
    tokens = {}
    for user, roles in USERS.items():
        auth.create_user(user, PASSWORD, roles)
        tokens[user] = auth.create_token(user, "test")
    client = TestClient(app)

    class Env:
        pass

    e = Env()
    e.app, e.client, e.auth, e.fake, e.script, e.clock, e.tokens, e.configs = (
        app, client, auth, fake, fake.script, clock, tokens, configs)  # fake.script: the list it consumes
    e.tmp = tmp_path
    e.as_ = lambda user: {"Authorization": f"Bearer {tokens[user]}"}
    return e


def wait_for(env, run_id, states, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = env.client.get(f"/api/runs/{run_id}", headers=env.as_("vera")).json()
        if run["state"] in states and run_id not in env.app.state.worker.active:
            return run
        time.sleep(0.2)
    raise AssertionError(f"run {run_id} never reached {states}; last {run['state']}")


@pytest.fixture
def target(cfg):
    reset_target(cfg)
    yield
    reset_target(cfg)


# ============================================================ permissions

RUN = "mig-doesnotexist"
ENDPOINTS = [  # (method, path, body, permission)
    ("GET", "/api/runs", None, "read"),
    ("GET", f"/api/runs/{RUN}", None, "read"),
    ("GET", f"/api/runs/{RUN}/chunks", None, "read"),
    ("GET", f"/api/runs/{RUN}/report", None, "read"),
    ("GET", f"/api/runs/{RUN}/events", None, "read"),
    ("GET", "/api/audit", None, "read"),
    ("GET", "/api/verifications", None, "read"),
    ("GET", "/api/verifications/ver-nope", None, "read"),
    ("POST", "/api/verifications", {"config": "nope", "target_schema": "app"}, "operate"),
    ("GET", "/api/evaluations", None, "read"),
    ("GET", "/api/evaluations/eval-nope", None, "read"),
    ("POST", "/api/runs", {"config": "nope"}, "operate"),
    ("POST", "/api/profile", {"config": "nope"}, "operate"),
    ("POST", "/api/drafts", {"name": "Bad Name", "goal": "g"}, "operate"),
    ("GET", "/api/profile?name=nope", None, "read"),
    ("GET", "/api/drafts", None, "read"),
    ("GET", "/api/drafts/nope", None, "read"),
    ("PUT", "/api/drafts/nope", {"contract": {}, "task": "", "answers": {}}, "operate_or_decide"),
    ("DELETE", "/api/drafts/nope", None, "operate_or_decide"),
    ("POST", "/api/drafts/nope/approve", {"contract": {}, "task": "", "answers": {}, "confirm": "nope"}, "decide"),
    ("GET", "/api/ddl", None, "read"),
    ("POST", "/api/drafts/nope/ddl", {"endpoint": "stub"}, "operate"),
    ("GET", "/api/drafts/nope/ddl", None, "read"),
    ("PUT", "/api/drafts/nope/ddl", {"files": {}}, "operate_or_decide"),
    ("POST", "/api/drafts/nope/ddl/approve", {"files": {}, "confirm": "nope"}, "decide"),
    ("DELETE", "/api/drafts/nope/ddl", None, "operate_or_decide"),
    ("POST", f"/api/runs/{RUN}/resume", None, "operate"),
    ("POST", f"/api/runs/{RUN}/approve", {"confirm": RUN}, "decide"),
    ("POST", f"/api/runs/{RUN}/reject", {"reason": "x"}, "decide"),
    ("POST", f"/api/runs/{RUN}/rollback", {"confirm": RUN}, "decide"),
    ("GET", "/api/admin/users", None, "admin"),
    ("POST", "/api/admin/users", {"username": "ada", "password": PASSWORD, "roles": ["viewer"]}, "admin"),
    ("PATCH", "/api/admin/users/nobody", {"disabled": True}, "admin"),
    ("POST", "/api/admin/users/nobody/tokens", {"name": "x"}, "admin"),
    ("GET", "/api/admin/tokens", None, "admin"),
    ("DELETE", "/api/admin/tokens/tok_nope", None, "admin"),
    ("GET", "/api/admin/settings", None, "admin"),
    ("PUT", "/api/admin/settings", {"separation_of_duties": True}, "admin"),
    ("PUT", "/api/setup/source", {"kind": "nope"}, "admin"),
    ("GET", "/api/admin/connections", None, "admin"),
    ("GET", "/api/admin/endpoints", None, "admin"),
    ("PUT", "/api/admin/endpoints/local-ollama", {"unknown_field": 1}, "admin"),
    ("GET", "/api/admin/column-tags", None, "admin"),
    ("PUT", "/api/admin/column-tags", {"config": "demo", "table": "x", "column": "y", "sensitive": True}, "admin"),
]
GRANTS = {"read": set(USERS), "operate": {"oscar", "solo"}, "decide": {"april", "solo"}, "admin": {"ada"}}
GRANTS["operate_or_decide"] = GRANTS["operate"] | GRANTS["decide"]


def test_permission_matrix(env):
    for method, path, body, permission in ENDPOINTS:
        r = env.client.request(method, path, json=body)
        assert r.status_code == 401, (method, path, "no credentials")
        for user in USERS:
            r = env.client.request(method, path, json=body, headers=env.as_(user))
            if user in GRANTS[permission]:
                assert r.status_code not in (401, 403), (method, path, user, r.status_code, r.text)
            else:
                assert r.status_code == 403, (method, path, user, r.status_code)


def test_revoked_expired_and_disabled_credentials_are_refused(env):
    owner = "vera"
    token_id = next(t["id"] for t in env.auth.list_tokens() if t["username"] == owner)
    assert env.client.get("/api/me", headers=env.as_(owner)).status_code == 200
    env.client.delete(f"/api/admin/tokens/{token_id}", headers=env.as_("ada"))
    assert env.client.get("/api/me", headers=env.as_(owner)).status_code == 401

    short = env.auth.create_token("vera", "short", ttl_s=60)
    assert env.client.get("/api/me", headers={"Authorization": f"Bearer {short}"}).status_code == 200
    env.clock.now += 61
    assert env.client.get("/api/me", headers={"Authorization": f"Bearer {short}"}).status_code == 401

    env.client.patch("/api/admin/users/oscar", json={"disabled": True}, headers=env.as_("ada"))
    assert env.client.get("/api/me", headers=env.as_("oscar")).status_code == 401


def test_secrets_are_stored_hashed(env):
    db = sqlite3.connect(env.tmp / "state.sqlite")
    dump = "\n".join(str(r) for t in ("users", "tokens") for r in db.execute(f"SELECT * FROM {t}"))
    assert PASSWORD not in dump
    assert not any(tok in dump for tok in env.tokens.values())
    assert "scrypt$" in dump


# ============================================================ sessions, CSRF, login protection


def login(env, user, password=PASSWORD, client=None):
    c = client or env.client
    return c.post("/api/auth/login", json={"username": user, "password": password})


def test_cookie_session_needs_the_csrf_header_for_mutations(env):
    client = TestClient(env.app)
    r = login(env, "oscar", client=client)
    assert r.status_code == 200 and "amigo_session" in r.cookies
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=strict" in r.headers["set-cookie"].lower()
    assert client.get("/api/me").json()["via"] == "session"
    r = client.post("/api/runs", json={"config": "nope"})
    assert r.status_code == 403 and "X-Amigo-Request" in r.text
    r = client.post("/api/runs", json={"config": "nope"}, headers={"X-Amigo-Request": "1"})
    assert r.status_code == 404  # authenticated and authorized; the config doesn't exist
    # Bearer tokens don't need the header.
    assert env.client.post("/api/runs", json={"config": "nope"}, headers=env.as_("oscar")).status_code == 404
    client.post("/api/auth/logout", headers={"X-Amigo-Request": "1"})
    assert client.get("/api/me").status_code == 401


def test_lockout_after_five_failures_is_audited_and_expires(env):
    for _ in range(5):
        assert login(env, "vera", "wrong password").status_code in (401, 423)
    r = login(env, "vera")  # right password, still locked
    assert r.status_code == 423 and int(r.headers["retry-after"]) > 0
    actions = [a["action"] for a in env.app.state.store.audit() if a["user"] == "vera"]
    assert actions.count("login_failed") == 4 and "login_locked" in actions and "login_blocked" in actions
    env.clock.now += 15 * 60 + 1
    assert login(env, "vera").status_code == 200


def test_login_is_rate_limited_per_username(env):
    for _ in range(10):
        assert login(env, "solo").status_code == 200
    r = login(env, "solo")
    assert r.status_code == 429 and "username" in r.text
    env.clock.now += 61
    assert login(env, "solo").status_code == 200  # a new window


def test_login_is_rate_limited_per_client_address(env):
    statuses = [login(env, f"someone{i}", "wrong").status_code for i in range(21)]
    assert statuses[:20] == [401] * 20  # distinct usernames: no lockout, just failures
    assert statuses[20] == 429  # ...but one address can't keep guessing
    assert any(a["action"] == "login_blocked" for a in env.app.state.store.audit())


def test_unknown_users_get_the_same_answer_as_wrong_passwords(env):
    assert login(env, "ghost", "whatever").json() == login(env, "vera", "nope").json()


# ============================================================ runs, decisions, separation of duties


def start(env, user="oscar", **body):
    r = env.client.post("/api/runs", json={"config": "demo", **body}, headers=env.as_(user))
    assert r.status_code == 202, r.text
    return r.json()


def test_full_flow_approve_then_roll_back(env, target):
    env.script += [fenced("bug1_null_email_dropped.customers.sql"), fenced()]
    before = live_app_fingerprint()
    started = start(env, "solo")
    run = wait_for(env, started["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert run["state"] == "AWAITING_APPROVAL" and run["attempt"] == 2
    assert run["config_hash"] == started["config_hash"] and len(run["config_hash"]) == 64
    assert live_app_fingerprint() == before

    r = env.client.post(f"/api/runs/{run['id']}/approve", json={"confirm": run["id"]}, headers=env.as_("oscar"))
    assert r.status_code == 403  # operators can't approve
    r = env.client.post(f"/api/runs/{run['id']}/approve", json={"confirm": run["id"]}, headers=env.as_("solo"))
    assert r.status_code == 403 and "separation of duties" in r.text  # solo started it
    r = env.client.post(f"/api/runs/{run['id']}/approve", json={"confirm": "wrong"}, headers=env.as_("april"))
    assert r.status_code == 400
    r = env.client.post(f"/api/runs/{run['id']}/approve", json={"confirm": run["id"]}, headers=env.as_("april"))
    assert r.status_code == 200 and r.json()["state"] == "DONE"
    assert live_app_fingerprint()[3] == scale.loadable_orders()  # the live app now has the orders

    report = env.client.get(f"/api/runs/{run['id']}/report", headers=env.as_("vera")).json()["report"]
    assert report["passed"]

    r = env.client.post(f"/api/runs/{run['id']}/rollback", json={"confirm": run["id"]}, headers=env.as_("april"))
    assert r.status_code == 200 and r.json()["state"] == "ROLLED_BACK"
    assert live_app_fingerprint()[2:] == (0, 0)

    audit = env.client.get(f"/api/audit?run_id={run['id']}", headers=env.as_("vera")).json()
    denied = [(a["user"], a["detail"].get("permission") or a["detail"].get("reason")) for a in audit
              if a["action"] == "denied"]
    assert ("oscar", "decide") in denied and ("solo", "separation_of_duties") in denied  # refusals are audited
    by_action = {a["action"]: a for a in audit}
    assert {"run_started", "approved", "rolled_back"} <= set(by_action)
    assert (by_action["run_started"]["user"], by_action["run_started"]["role"]) == ("solo", "operator")
    assert (by_action["approved"]["user"], by_action["approved"]["role"]) == ("april", "approver")
    assert by_action["approved"]["detail"]["config_hash"] == started["config_hash"]


def test_separation_of_duties_off_lets_the_starter_approve(env, target):
    env.client.put("/api/admin/settings", json={"separation_of_duties": False}, headers=env.as_("ada"))
    env.script += [fenced()]
    run = wait_for(env, start(env, "solo")["id"], {"AWAITING_APPROVAL", "FAILED"})
    r = env.client.post(f"/api/runs/{run['id']}/approve", json={"confirm": run["id"]}, headers=env.as_("solo"))
    assert r.status_code == 200
    assert any(a["action"] == "settings_changed" and a["user"] == "ada" for a in env.app.state.store.audit())


def test_settings_cli_turns_separation_of_duties_off_and_is_audited_like_the_ui(env, target, monkeypatch, capsys):
    from amigo.cli import main

    monkeypatch.setenv("AMIGO_STATE_DB", str(env.tmp / "state.sqlite"))  # the app's own state database
    assert main(["admin", "settings", "--separation-of-duties", "off"]) == 0
    assert "separation-of-duties: off" in capsys.readouterr().out
    assert env.client.get("/api/admin/settings", headers=env.as_("ada")).json() == {
        "separation_of_duties": False, "reveal_roles": [], "profile_top_values": False}

    env.script += [fenced()]
    run = wait_for(env, start(env, "solo")["id"], {"AWAITING_APPROVAL", "FAILED"})
    r = env.client.post(f"/api/runs/{run['id']}/approve", json={"confirm": run["id"]}, headers=env.as_("solo"))
    assert r.status_code == 200  # the starter may approve once it's off

    env.client.put("/api/admin/settings", json={"separation_of_duties": True}, headers=env.as_("ada"))
    changes = [a for a in env.app.state.store.audit() if a["action"] == "settings_changed"]
    by_user = {a["user"]: a for a in changes}
    assert (by_user["local-cli"]["role"], by_user["local-cli"]["detail"]) == (
        "admin", {"separation_of_duties": {"from": True, "to": False}})
    assert by_user["ada"]["detail"] == {"separation_of_duties": {"from": False, "to": True}}  # the UI's entry, same shape
    assert main(["admin", "settings"]) == 0 and "separation-of-duties: on" in capsys.readouterr().out


def test_reject_drops_app_next_and_frees_the_target(env, target):
    env.script += [fenced()]
    run = wait_for(env, start(env)["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert target_q("SELECT to_regnamespace('app_next') IS NOT NULL")
    r = env.client.post(f"/api/runs/{run['id']}/reject", json={"reason": "not today"}, headers=env.as_("april"))
    assert r.status_code == 200 and r.json()["state"] == "REJECTED"
    assert target_q("SELECT to_regnamespace('app_next') IS NULL"), "reject must drop app_next"
    assert target_q("SELECT status FROM amigo_meta.runs WHERE run_id = %s", (run["load_run_id"],)) == "rejected"
    # The target is free: a new full run can start and load.
    env.script += [fenced()]
    again = wait_for(env, start(env)["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert again["state"] == "AWAITING_APPROVAL"


def test_dry_run_never_touches_the_target(env, target):
    before = live_app_fingerprint()
    env.script += [fenced()]
    run = wait_for(env, start(env, dry_run=True)["id"], {"SAMPLE_PASSED", "FAILED"})
    assert run["state"] == "SAMPLE_PASSED" and run["load_run_id"] is None and run["dry_run"] == 1
    assert live_app_fingerprint() == before
    assert target_q("SELECT to_regnamespace('amigo_meta') IS NULL")  # no engine run ever reached the target


def target_q(sql, params=()):
    with psycopg.connect(settings.target_read_dsn()) as conn:
        return conn.execute(sql, params).fetchone()[0]


# ============================================================ SSE


def read_sse(client, path, headers):
    events, current = [], {}
    with client.stream("GET", path, headers=headers) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith(":"):
                continue
            if not line:
                if current:
                    events.append(current)
                current = {}
                continue
            key, _, value = line.partition(": ")
            current[key] = value
    return events


def test_events_stream_in_order_and_resume_from_last_event_id(env, target):
    env.script += [fenced()]
    run = wait_for(env, start(env, dry_run=True)["id"], {"SAMPLE_PASSED", "FAILED"})
    events = read_sse(env.client, f"/api/runs/{run['id']}/events", env.as_("vera"))
    assert events[-1]["event"] == "end"
    ids = [int(e["id"]) for e in events if "id" in e]
    assert ids == sorted(ids) and len(ids) > 5
    states = [json.loads(e["data"])["payload"]["to"] for e in events if e.get("event") == "state"]
    assert states[-1] == "SAMPLE_PASSED"
    middle = ids[len(ids) // 2]
    resumed = read_sse(env.client, f"/api/runs/{run['id']}/events", env.as_("vera") | {"Last-Event-ID": str(middle)})
    assert [int(e["id"]) for e in resumed if "id" in e] == [i for i in ids if i > middle]


# ============================================================ data visibility for people


def test_no_raw_tagged_value_appears_in_any_api_response(env, target):
    env.script += [fenced("bug1_null_email_dropped.customers.sql"), fenced()]
    run = wait_for(env, start(env, dry_run=True)["id"], {"SAMPLE_PASSED", "FAILED"})
    # The raw values, read straight from the ledger (never through the API).
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        failures = [r[0] for r in conn.execute(
            "SELECT failure FROM amigo_meta.chunks WHERE run_id = ANY(%s) AND failure IS NOT NULL",
            (run["sample_run_ids"],))]
    raw = {v for f in failures for check in f.values() for s in check.get("samples", [])
           for side in ("source", "target") for col in ("email", "phone")
           if isinstance(v := (s.get(side) or {}).get(col), str) and len(v.strip()) >= 4}
    # 3+ at full size; the CI seed (scale 0.1) has a single customer chunk with 2.
    assert len(raw) >= (3 if scale.SCALE >= 1 else 2), "the failing sample should contain tagged values to hide"

    paths = ["/api/runs", f"/api/runs/{run['id']}", f"/api/runs/{run['id']}/chunks",
             f"/api/runs/{run['id']}/report", "/api/audit", f"/api/audit?run_id={run['id']}"]
    bodies = [env.client.get(p, headers=env.as_(user)).text for p in paths for user in USERS]
    bodies.append("\n".join(str(e) for e in read_sse(env.client, f"/api/runs/{run['id']}/events", env.as_("ada"))))
    for body in bodies:
        leaked = [v for v in raw if v in body or json.dumps(v)[1:-1] in body]
        assert not leaked, leaked[:3]
    chunks = env.client.get(f"/api/runs/{run['id']}/chunks", headers=env.as_("ada")).text
    assert re.search(r"\[\d+ chars: ", chunks), "tagged values should appear as descriptions"


TAGGED_LATER = [("customers", "created_at", "legacy.customers"), ("orders", "placed_at", "legacy.orders"),
                ("orders", "customer_id", "legacy.orders")]
STRIPPED_KEYS = {"name", "type", "nullable", "sensitive"}


def test_no_profile_response_holds_a_value_of_a_tagged_column(env):
    """CLAUDE.md: no API response, for any role, holds a raw value of a tagged column. A profile keeps the
    min and max of number and date columns, so a tagged date or number would leak through it: the profiler
    computes nothing from a tagged column, and the profile endpoints cut one tagged after the profile was
    saved."""
    def entries(p, wanted):
        by_table = {t["name"]: t for t in p["tables"]}
        return [next(c for c in by_table[src]["columns"] if c["name"] == col) for _, col, src in wanted]

    with psycopg.connect(settings.source_dsn()) as conn:  # the raw values, read straight from the source
        raw = {v for _, col, src in TAGGED_LATER[:2]
               for v in conn.execute(f"SELECT min({col})::text, max({col})::text FROM {src}").fetchone()}
    assert len(raw) >= 3  # the two columns can share a min or max
    # Before the tags: the profile does hold those values (so the checks below can see a leak).
    saved = env.client.post("/api/profile", json={"config": "demo"}, headers=env.as_("oscar"))
    assert saved.status_code == 200, saved.text
    assert all(v in saved.text for v in raw)
    for table, column, _ in TAGGED_LATER:
        r = env.client.put("/api/admin/column-tags", headers=env.as_("ada"),
                           json={"config": "demo", "table": table, "column": column, "sensitive": True})
        assert r.status_code == 200, r.text
    # The profile saved before the tags, as every role sees it.
    for user in USERS:
        r = env.client.get("/api/profile", headers=env.as_(user))
        assert r.status_code == 200, r.text
        assert not [v for v in raw if v in r.text], user
        assert all(set(c) <= STRIPPED_KEYS and c["sensitive"] for c in entries(r.json()["profile"], TAGGED_LATER))
    # A new profile: nothing is computed from the tagged columns, in the response or the saved file.
    for user in ("oscar", "solo"):  # the roles that may profile
        r = env.client.post("/api/profile", json={"config": "demo"}, headers=env.as_(user))
        assert r.status_code == 200, r.text
        assert not [v for v in raw if v in r.text], user
        assert all(set(c) <= STRIPPED_KEYS for c in entries(r.json(), TAGGED_LATER))
    on_disk = (env.configs.parent / "profiles" / "postgres-legacy.json").read_text()
    assert not [v for v in raw if v in on_disk]


def test_people_see_config_names_in_errors_but_not_values_that_look_like_names(cfg):
    from amigo.api import visibility
    assert visibility.sql_error(cfg, 'column "email" of relation "customers" does not exist LINE 2: x') == \
        'column "email" of relation "customers" does not exist'
    for value in ("jose", "john.smith"):
        assert f'"{value}"' not in visibility.sql_error(cfg, f'invalid input syntax for type bigint: "{value}"')


# ============================================================ config snapshots


def test_untagging_a_column_mid_run_does_not_change_that_runs_masking(env, target):
    """Start a run, untag email and phone through the admin API, then let the run
    proceed: its feedback still describes them, because it uses its snapshot."""
    orch, store = env.app.state.orch, env.app.state.store
    env.script += [fenced("bug1_null_email_dropped.customers.sql"), fenced()]
    run_id = orch.start(RunOptions(config_path=str(env.configs / "demo.toml"), models_path=str(env.configs / "models.toml"),
                                   dry_run=True, started_by="oscar"))
    hash_before = store.get_run(run_id)["config_hash"]
    for column in ("email", "phone"):
        r = env.client.put("/api/admin/column-tags", headers=env.as_("ada"),
                           json={"config": "demo", "table": "customers", "column": column, "sensitive": False})
        assert r.status_code == 200 and "-  sensitive = true" in r.json()["diff"]
    from amigo.checker.config import load_config
    assert not load_config(env.configs / "demo.toml").tables[0].sensitive_columns()  # the file is untagged now
    run = orch.run(run_id)
    assert run["state"] == "SAMPLE_PASSED"
    feedback_text = env.fake.requests[1].messages[-1].content
    assert re.search(r'"phone": "\[\d+ chars', feedback_text), "the snapshot still tags phone"
    assert not re.search(r"\+1-555-\d{4}", feedback_text)
    assert store.get_run(run_id)["config_hash"] == hash_before
    assert env.client.get(f"/api/runs/{run_id}", headers=env.as_("vera")).json()["config_hash"] == hash_before
    # Untagging changed the contract: a new run is refused until an approver approves it again.
    with pytest.raises(RunRefused, match="changed after april approved it"):
        orch.start(RunOptions(config_path=str(env.configs / "demo.toml"), models_path=str(env.configs / "models.toml"),
                              dry_run=True))
    approve(store, env.configs / "demo.toml", REPO / "tasks" / "demo.md")
    # A run started after the edit, and its approval, gets the new config, and a new hash.
    later = orch.start(RunOptions(config_path=str(env.configs / "demo.toml"), models_path=str(env.configs / "models.toml"),
                                  dry_run=True))
    assert store.get_run(later)["config_hash"] != hash_before


# ============================================================ admin edits


def test_invalid_admin_edits_are_rejected_and_leave_files_unchanged(env):
    models, demo = env.configs / "models.toml", env.configs / "demo.toml"
    m0, d0 = models.read_text(), demo.read_text()
    for changes in ({"context_window": -1}, {"api_key": "sk-123"}, {"locality": "somewhere"}):
        r = env.client.put("/api/admin/endpoints/local-ollama", json=changes, headers=env.as_("ada"))
        assert r.status_code == 400, changes
    r = env.client.put("/api/admin/column-tags", headers=env.as_("ada"),
                       json={"config": "demo", "table": "customers", "column": "id", "sensitive": True})
    assert r.status_code == 400 and "key" in r.text
    for bad in ("../models", "models", "Demo"):
        r = env.client.put("/api/admin/column-tags", headers=env.as_("ada"),
                           json={"config": bad, "table": "customers", "column": "email", "sensitive": True})
        assert r.status_code == 400, bad
    assert models.read_text() == m0 and demo.read_text() == d0
    rejected = [a for a in env.app.state.store.audit() if a["action"].endswith("_rejected")]
    assert len(rejected) >= 4 and all(a["user"] == "ada" and a["role"] == "admin" for a in rejected)


def test_valid_endpoint_edit_keeps_comments_and_is_audited_with_a_diff(env):
    r = env.client.put("/api/admin/endpoints/local-ollama", json={"timeout_seconds": 120}, headers=env.as_("ada"))
    assert r.status_code == 200 and "+timeout_seconds = 120" in r.json()["diff"]
    text = (env.configs / "models.toml").read_text()
    assert "# Model endpoints. Admin-owned." in text and "timeout_seconds = 120" in text
    entry = next(a for a in env.app.state.store.audit() if a["action"] == "endpoint_updated")
    assert "+timeout_seconds = 120" in entry["detail"]["diff"]


def test_connections_are_read_only_and_never_show_passwords(env, monkeypatch):
    # Dev passwords equal the role names, so use unmistakable ones for this check.
    for name, port in (("SOURCE_DSN", 5433), ("STAGING_READ_DSN", 5434), ("TARGET_READ_DSN", 5435)):
        monkeypatch.setenv(name, f"postgresql://amigo_reader:pw-SENTINEL-{name}@db.internal:{port}/amigo")
    r = env.client.get("/api/admin/connections", headers=env.as_("ada"))
    assert r.status_code == 200
    assert "SENTINEL" not in r.text and "password" not in r.text.lower()
    conns = {c["name"]: c for c in r.json()}
    for name in ("source", "staging_read", "target_read"):
        c = conns[name]
        assert c["read_only"] and c["user"] == "amigo_reader" and c["host"] == "db.internal" and c["secret_set"]


# ============================================================ same origin, UI, stub isolation


def test_no_cors_and_api_404s_are_json(env):
    r = env.client.options("/api/runs", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    from starlette.middleware.cors import CORSMiddleware
    assert not any(m.cls is CORSMiddleware for m in env.app.user_middleware)
    r = env.client.get("/api/does-not-exist", headers=env.as_("vera"))
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


def test_the_built_ui_is_served_from_the_same_origin(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Amigo</title>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    client = TestClient(create_app(state_db=tmp_path / "s.sqlite", ui_dist=dist))
    assert "Amigo" in client.get("/").text
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert "Amigo" in client.get("/runs/mig-123").text  # SPA route
    assert client.get("/../../etc/passwd").status_code in (200, 404) and "root:" not in client.get("/../../etc/passwd").text
    assert client.get("/api/runs").status_code == 401  # the API is not shadowed by the UI


def test_models_toml_has_no_endpoint_pointing_at_the_stub():
    from amigo.models import load_endpoints

    stub = load_endpoints(REPO / "tests" / "fixtures" / "models_stub.toml").endpoints["stub"]
    real = load_endpoints(REPO / "configs" / "models.toml")
    for name, ep in real.endpoints.items():
        assert ep.base_url.rstrip("/") != stub.base_url.rstrip("/"), name
        assert ":11555" not in ep.base_url and "stub" not in (name + ep.model).lower(), name
    assert "11555" not in (REPO / "configs" / "models.toml").read_text()


def test_the_stub_server_speaks_openai_compatible_http(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("stub_model", REPO / "scripts" / "stub_model.py")
    stub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stub)
    server = stub.make_server(0, ["bug7_chunk_boundary_off_by_one.orders.sql", "correct"])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        from amigo.agent.loop import parse_fenced
        from amigo.models import Message
        from amigo.models.endpoints import Endpoint
        from amigo.models.openai_compat import OpenAICompatibleClient

        ep = Endpoint(name="stub", base_url=f"http://127.0.0.1:{server.server_port}/v1", model="m",
                      locality="internal", context_window=32768, supports_tools=False)
        client = OpenAICompatibleClient(ep)
        first = parse_fenced(client.complete([Message("user", "go")], None, strict=False, timeout_s=5).text,
                             ["customers", "orders"])
        second = parse_fenced(client.complete([Message("user", "go")], None, strict=False, timeout_s=5).text,
                              ["customers", "orders"])
        assert "id > :lo" in first["orders"] and "id >= :lo" in second["orders"]
    finally:
        server.shutdown()



# ============================================================ password rules, persistence, bind warning


@pytest.mark.parametrize("password, error", [
    ("short-pass1", "at least 12"),         # 11 characters
    ("newperson123", "not be the username"),
    ("  NEWPERSON123 ", "not be the username"),
])
def test_password_rules_in_the_user_api(env, password, error):
    r = env.client.post("/api/admin/users", headers=env.as_("ada"),
                        json={"username": "newperson123", "password": password, "roles": ["viewer"]})
    assert r.status_code == 400 and error in r.text
    assert env.client.post("/api/admin/users", headers=env.as_("ada"), json={
        "username": "newperson123", "password": "twelve-chars", "roles": ["viewer"]}).status_code == 201
    r = env.client.patch("/api/admin/users/newperson123", headers=env.as_("ada"), json={"password": "too-short"})
    assert r.status_code == 400 and "at least 12" in r.text


@pytest.mark.parametrize("password, error", [("eleven-char", "at least 12"), ("cli-person-01", "not be the username")])
def test_password_rules_in_create_user_cli(tmp_path, monkeypatch, capsys, password, error):
    from amigo.cli import main

    monkeypatch.setenv("AMIGO_STATE_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("PW", password)
    assert main(["admin", "create-user", "--username", "cli-person-01", "--role", "viewer", "--password-env", "PW"]) == 1
    assert error in capsys.readouterr().err
    monkeypatch.setenv("PW", "a-proper-password")
    assert main(["admin", "create-user", "--username", "cli-person-01", "--role", "viewer", "--password-env", "PW"]) == 0


def test_lockout_survives_a_server_restart(env):
    for _ in range(5):
        login(env, "vera", "wrong password")
    assert login(env, "vera").status_code == 423
    # A brand-new app on the same state database: counters and lockouts are in SQLite.
    restarted = create_app(state_db=env.tmp / "state.sqlite", models_path=env.configs / "models.toml",
                           configs_dir=env.configs, ui_dist=env.tmp / "no-ui", clock=env.clock)
    client = TestClient(restarted)
    r = client.post("/api/auth/login", json={"username": "vera", "password": PASSWORD})
    assert r.status_code == 423 and int(r.headers["retry-after"]) > 0
    env.clock.now += 15 * 60 + 1
    assert client.post("/api/auth/login", json={"username": "vera", "password": PASSWORD}).status_code == 200


@pytest.mark.parametrize("host, secure, warns", [
    ("127.0.0.1", "0", False), ("localhost", "0", False), ("::1", "0", False),
    ("0.0.0.0", "0", True), ("192.168.1.20", "0", True), ("0.0.0.0", "1", False),
])
def test_startup_warning_when_exposed_without_secure_cookies(monkeypatch, caplog, capsys, host, secure, warns):
    import uvicorn

    from amigo.cli import main

    monkeypatch.setenv("AMIGO_COOKIE_SECURE", secure)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)  # don't actually serve
    monkeypatch.setattr("amigo.api.app.create_app", lambda *a, **k: None)
    with caplog.at_level("WARNING", logger="amigo.api"):
        assert main(["serve", "--host", host]) == 0
    logged = any("AMIGO_COOKIE_SECURE" in r.getMessage() for r in caplog.records)
    assert logged is warns and ("WARNING:" in capsys.readouterr().err) is warns


# ============================================================ M5 backend additions


def test_catalog_lists_configs_endpoints_and_tasks_for_every_role(env, monkeypatch):
    monkeypatch.setenv("AMIGO_SECRET_FOR_TEST", "sk-must-not-leak")
    for user in USERS:
        r = env.client.get("/api/catalog", headers=env.as_(user))
        assert r.status_code == 200
    body = r.json()
    demo = next(c for c in body["configs"] if c["name"] == "demo")
    assert demo["sensitive"] is True and demo["invariants"]
    customers = next(t for t in demo["tables"] if t["name"] == "customers")
    assert {c["name"] for c in customers["columns"] if c["sensitive"]} == {"email", "phone"}
    assert next(c for c in customers["columns"] if c["name"] == "id")["key"] is True
    assert all(t["estimated_chunks"] and t["estimated_chunks"] > 0 for t in demo["tables"])
    untagged = next(c for c in body["configs"] if c["name"] == "demo_untagged")
    assert untagged["sensitive"] is False
    hosted = [("groq-gpt-oss-120b", "openai/gpt-oss-120b"), ("groq-qwen3-8-27b", "qwen/qwen3.8-27b"),
              ("groq-gpt-oss-20b", "openai/gpt-oss-20b"), ("gemini-4-hydrogen", "gemini-4-hydrogen"),
              ("claude-sonnet-5-5", "claude-sonnet-5-5"), ("claude-sonnet-5-6", "claude-sonnet-5-6")]
    local = [("local-ollama", "qwen2.5-coder:7b"), ("local-llama", "llama3.1:8b")]
    assert body["endpoints"] == [{"name": n, "locality": "internal", "model": m, "supports_tools": False,
                                  "stub": False} for n, m in local] + [
        {"name": n, "locality": "external", "model": m, "supports_tools": True, "stub": False} for n, m in hosted]
    assert body["tasks"] == ["demo", "shop_mongo"] and "models" not in {c["name"] for c in body["configs"]}
    assert "sk-must-not-leak" not in r.text and "api_key" not in r.text


def test_run_view_has_tagged_columns_and_events_carry_each_attempts_sql(env, target):
    env.script += [fenced("bug1_null_email_dropped.customers.sql"), fenced()]
    run = wait_for(env, start(env, dry_run=True)["id"], {"SAMPLE_PASSED", "FAILED"})
    assert run["sensitive_columns"] == {"customers": ["email", "phone"]}
    events = [json.loads(e["data"]) for e in read_sse(env.client, f"/api/runs/{run['id']}/events", env.as_("vera"))
              if e.get("event") == "attempt_finished"]
    sql = [e["payload"]["transforms"] for e in events]
    assert len(sql) == 2 and "email IS NOT NULL" in sql[0]["customers"] and "email IS NOT NULL" not in sql[1]["customers"]
    chunk_events = [e for e in read_sse(env.client, f"/api/runs/{run['id']}/events", env.as_("vera"))
                    if e.get("event") in ("chunk", "chunks")]
    assert chunk_events and all(e["event"] == "chunks" for e in chunk_events)  # batched only
    payload = json.loads(chunk_events[0]["data"])["payload"]
    assert {"engine_run_id", "db", "mode", "updates"} <= set(payload)


def test_tool_call_format_can_be_set_and_a_bad_value_is_rejected(env):
    r = env.client.put("/api/admin/endpoints/local-ollama", json={"tool_call_format": "text_json"},
                       headers=env.as_("ada"))
    assert r.status_code == 200 and '+tool_call_format = "text_json"' in r.json()["diff"]
    r = env.client.put("/api/admin/endpoints/local-ollama", json={"tool_call_format": "xml"}, headers=env.as_("ada"))
    assert r.status_code == 400


def test_an_endpoint_read_from_the_api_can_be_saved_back_unchanged(env):
    """The admin page sends back what it read; every field it reads must be one it may write."""
    from amigo.models.endpoints import load_endpoints

    models = env.configs / "models.toml"
    before = load_endpoints(models)
    for name, e in env.client.get("/api/admin/endpoints", headers=env.as_("ada")).json()["endpoints"].items():
        assert "stub" not in e
        e = {k: v for k, v in e.items() if v is not None}  # TOML has no null; the page sends only edited fields
        r = env.client.put(f"/api/admin/endpoints/{name}", json=e, headers=env.as_("ada"))
        assert r.status_code == 200, (name, r.text)
    assert load_endpoints(models) == before


def test_rate_limit_fields_can_be_set_and_cleared_but_stub_cannot_be_set(env):
    models = env.configs / "models.toml"
    r = env.client.put("/api/admin/endpoints/local-ollama", json={"tokens_per_minute": 8000}, headers=env.as_("ada"))
    assert r.status_code == 200 and "+tokens_per_minute = 8000" in r.json()["diff"]
    r = env.client.put("/api/admin/endpoints/local-ollama", json={"tokens_per_minute": None}, headers=env.as_("ada"))
    assert r.status_code == 200 and "-tokens_per_minute = 8000" in r.json()["diff"]
    before = models.read_text()
    r = env.client.put("/api/admin/endpoints/local-ollama", json={"stub": True}, headers=env.as_("ada"))
    assert r.status_code == 400 and models.read_text() == before
