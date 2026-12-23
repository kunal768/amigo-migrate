"""Milestone 5: review, approve and lock. A draft is reviewed item by item, an approver other than the person who
asked for it approves it, and runs use only an approved contract whose files still match their hashes."""

import hashlib
import json
import shutil
import tomllib

import pytest
from fastapi.testclient import TestClient

from amigo import contracts
from amigo.api.app import create_app
from amigo.cli import main
from amigo.models.fake import FakeModelClient
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.states import InvalidTransition
from amigo.orchestrator.store import Store
from tests.approved import approve
from tests.test_drafter import GOAL, REPO, models_file, stub_port  # noqa: F401 (fixture)

PASSWORD = "correct horse battery"
USERS = {"oscar": ["operator"], "april": ["approver"], "solo": ["operator", "approver"], "vera": ["viewer"],
         "ada": ["admin"]}


def project(tmp_path):
    """A project folder: configs/demo.toml (seed paths made absolute), tasks/demo.md, a copy of the demo DDL."""
    configs, tasks, ddl = tmp_path / "configs", tmp_path / "tasks", tmp_path / "ddl"
    configs.mkdir()
    tasks.mkdir()
    ddl.mkdir()
    for name in ("target_schema.sql", "target_indexes.sql", "target_constraints.sql"):
        shutil.copy(REPO / "seed" / name, ddl / name.removeprefix("target_"))
    text = (REPO / "configs" / "demo.toml").read_text()
    for name in ("target_schema.sql", "target_indexes.sql", "target_constraints.sql"):
        text = text.replace(f'"../seed/{name}"', f'"{ddl / name.removeprefix("target_")}"')
    text = text.replace('"../seed/', f'"{REPO}/seed/')
    (configs / "demo.toml").write_text(text)
    shutil.copy(REPO / "tasks" / "demo.md", tasks / "demo.md")
    return configs, tasks, ddl


@pytest.fixture
def app(tmp_path, stub_port):  # noqa: F811
    configs, tasks, ddl = project(tmp_path)
    models = models_file(tmp_path, stub_port, "valid")
    application = create_app(state_db=tmp_path / "state.sqlite", models_path=models, configs_dir=configs,
                             tasks_dir=tasks, ui_dist=tmp_path / "no-ui")
    for user, roles in USERS.items():
        application.state.auth.create_user(user, PASSWORD, roles)

    class App:
        pass

    a = App()
    a.app, a.client, a.store, a.configs, a.tasks, a.ddl, a.models = (
        application, TestClient(application), application.state.store, configs, tasks, ddl, models)
    a.h = {u: {"Authorization": f"Bearer {application.state.auth.create_token(u, 't')}"} for u in USERS}
    return a


def drafted(a, by="oscar", name="legacy"):
    r = a.client.post("/api/drafts", json={"name": name, "goal": GOAL}, headers=a.h[by])
    assert r.status_code == 200, r.text
    return a.client.get(f"/api/drafts/{name}", headers=a.h["vera"]).json()


def answered(review: dict) -> dict:
    return {q: "Yes: keep it as drafted." for q in review["open_questions"]}


def actions(a, action: str) -> list[dict]:
    return [e for e in a.store.audit() if e["action"] == action]


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ============================================================ the review API


def test_a_draft_goes_from_goal_to_an_approved_contract(app):
    a = app
    review = drafted(a)
    assert [d["name"] for d in a.client.get("/api/drafts", headers=a.h["vera"]).json()] == ["legacy"]
    assert review["approved"] is None and review["request"]["requested_by"] == "oscar"
    assert review["open_questions"] and "customers.email" in review["protected_tags"]
    assert all(c.get("why") for t in review["draft"]["tables"] for c in t["columns"])  # every item has its reason

    # Edit one rule and answer the questions, as the operator; the viewer can't.
    contract = review["draft"]
    orders = next(t for t in contract["tables"] if t["name"] == "orders")
    orders["quarantine"]["orphan_condition"] = "s.customer_id IS NULL OR " + orders["quarantine"]["orphan_condition"]
    body = {"contract": contract, "task": review["task"] + "\nOrders with no customer id are quarantined too.\n",
            "answers": answered(review)}
    assert a.client.put("/api/drafts/legacy", json=body, headers=a.h["vera"]).status_code == 403
    saved = a.client.put("/api/drafts/legacy", json=body, headers=a.h["oscar"])
    assert saved.status_code == 200, saved.text
    assert saved.json()["answers"] == answered(review)
    assert "s.customer_id IS NULL OR" in (a.configs / "legacy.draft.toml").read_text()

    # Approval: the approver role, and the name retyped.
    assert a.client.post("/api/drafts/legacy/approve", json=body | {"confirm": "legacy"}, headers=a.h["oscar"]).status_code == 403
    assert a.client.post("/api/drafts/legacy/approve", json=body | {"confirm": "nope"}, headers=a.h["april"]).status_code == 400
    r = a.client.post("/api/drafts/legacy/approve", json=body | {"confirm": "legacy"}, headers=a.h["april"])
    assert r.status_code == 200, r.text
    config, task = a.configs / "legacy.toml", a.tasks / "legacy.md"
    assert r.json()["config_sha256"] == sha(config) and r.json()["task_sha256"] == sha(task)
    assert not (a.configs / "legacy.draft.toml").exists() and not (a.tasks / "legacy.draft.md").exists()
    assert "Orders with no customer id are quarantined too." in task.read_text()
    assert "Approved by april" in config.read_text() and "s.customer_id IS NULL OR" in config.read_text()

    record = a.store.latest_approval(str(config.resolve()))
    assert record["approved_by"] == "april" and record["requested_by"] == "oscar" and record["via"] == "review"
    assert record["answers"] == answered(review)
    [entry] = actions(a, "contract_approved")
    assert entry["user"] == "april" and entry["role"] == "approver" and entry["detail"]["contract"] == "legacy"
    assert entry["detail"]["config_sha256"] == sha(config) and entry["detail"]["requested_by"] == "oscar"
    assert entry["detail"]["edited"] == ["tables.orders.quarantine"]
    assert {e["user"] for e in actions(a, "draft_edited")} == {"oscar"}

    catalog = {c["name"]: c for c in a.client.get("/api/catalog", headers=a.h["vera"]).json()["configs"]}
    assert catalog["legacy"]["approval"]["approved"] and catalog["legacy"]["approval"]["task"] == "legacy"
    assert a.client.get("/api/drafts", headers=a.h["vera"]).json() == []


def test_the_person_who_asked_for_a_draft_cannot_approve_it(app):
    a = app
    review = drafted(a, by="solo")
    body = {"contract": review["draft"], "task": review["task"], "answers": answered(review), "confirm": "legacy"}
    r = a.client.post("/api/drafts/legacy/approve", json=body, headers=a.h["solo"])
    assert r.status_code == 403 and "separation of duties" in r.json()["detail"]
    [denied] = actions(a, "denied")
    assert denied["user"] == "solo" and denied["detail"]["reason"] == "separation_of_duties"
    assert not (a.configs / "legacy.toml").exists()
    assert a.client.post("/api/drafts/legacy/approve", json=body, headers=a.h["april"]).status_code == 200


def test_every_open_question_needs_an_answer_before_approval(app):
    a = app
    review = drafted(a)
    body = {"contract": review["draft"], "task": review["task"], "answers": {}, "confirm": "legacy"}
    r = a.client.post("/api/drafts/legacy/approve", json=body, headers=a.h["april"])
    assert r.status_code == 422 and r.json()["detail"]["errors"][0].startswith("unanswered:")
    assert not (a.configs / "legacy.toml").exists() and (a.configs / "legacy.draft.toml").exists()
    assert actions(a, "approve_contract_refused")[0]["user"] == "april"


def test_an_invalid_edit_is_refused_with_what_to_fix(app):
    a = app
    review = drafted(a)
    contract = review["draft"]
    contract["tables"][0]["columns"][0]["type"] = "string"
    r = a.client.put("/api/drafts/legacy", json={"contract": contract, "task": review["task"], "answers": {}},
                     headers=a.h["oscar"])
    assert r.status_code == 422 and any("type" in e for e in r.json()["detail"]["errors"])


def test_only_an_approver_removes_a_drafted_sensitive_tag_and_it_is_audited(app):
    a = app
    review = drafted(a)

    def without(contract, untag=None, drop=None):
        c = json.loads(json.dumps(contract))
        customers = next(t for t in c["tables"] if t["name"] == "customers")
        for col in customers["columns"]:
            if col["name"] == untag:
                col["sensitive"] = False
        customers["columns"] = [col for col in customers["columns"] if col["name"] != drop]
        return c

    for edited in (without(review["draft"], untag="email"), without(review["draft"], drop="email")):
        r = a.client.put("/api/drafts/legacy", json={"contract": edited, "task": review["task"], "answers": {}},
                         headers=a.h["oscar"])
        assert r.status_code == 403 and "only an approver" in r.json()["detail"]
    assert [e["detail"]["reason"] for e in actions(a, "denied")] == ["sensitive_tag_removal"] * 2
    assert "sensitive = true" in (a.configs / "legacy.draft.toml").read_text()  # nothing was saved

    r = a.client.put("/api/drafts/legacy", json={"contract": without(review["draft"], untag="email"),
                                                 "task": review["task"], "answers": {}}, headers=a.h["april"])
    assert r.status_code == 200, r.text
    [removed] = actions(a, "sensitive_tag_removed")
    assert removed["user"] == "april" and removed["detail"] == {"contract": "legacy", "column": "customers.email",
                                                                 "stage": "draft"}


def test_a_tag_of_the_current_contract_the_draft_lacks_goes_only_at_approval(app):
    """An operator may save a draft that lacks a tag of the contract it replaces (the model left it out);
    the tag stays protected and goes only when an approver approves, audited."""
    a = app
    first = drafted(a)
    contract = json.loads(json.dumps(first["draft"]))
    customers = next(t for t in contract["tables"] if t["name"] == "customers")
    untagged = next(c for c in customers["columns"] if not c.get("sensitive") and c["name"] != customers["key"])
    untagged["sensitive"] = True  # the approver tags one more column
    body = {"contract": contract, "task": first["task"], "answers": answered(first), "confirm": "legacy"}
    r = a.client.post("/api/drafts/legacy/approve", json=body, headers=a.h["april"])
    assert r.status_code == 200, r.text

    again = a.client.post("/api/drafts", json={"name": "legacy", "goal": GOAL}, headers=a.h["oscar"])
    assert again.status_code == 200, again.text
    review = a.client.get("/api/drafts/legacy", headers=a.h["oscar"]).json()
    lost = f"customers.{untagged['name']}"
    assert lost in review["protected_tags"]
    saved = a.client.put("/api/drafts/legacy", json={"contract": review["draft"], "task": review["task"],
                                                     "answers": answered(review)}, headers=a.h["oscar"])
    assert saved.status_code == 200, saved.text
    assert not actions(a, "sensitive_tag_removed")

    body = {"contract": review["draft"], "task": review["task"], "answers": answered(review), "confirm": "legacy"}
    assert a.client.post("/api/drafts/legacy/approve", json=body, headers=a.h["april"]).status_code == 200
    [removed] = actions(a, "sensitive_tag_removed")
    assert removed["user"] == "april" and removed["detail"] == {"contract": "legacy", "column": lost, "stage": "approval"}


def test_where_the_data_comes_from_and_goes_is_not_the_reviewers_to_change(app):
    a = app
    review = drafted(a)
    contract = review["draft"] | {"target_schema": "elsewhere_next", "live_schema": "elsewhere",
                                  "source": {"kind": "mongodb", "database": "x"},
                                  "target_ddl": {"schema_file": "/tmp/x.sql", "indexes_file": "/tmp/y.sql",
                                                 "constraints_file": "/tmp/z.sql"}}
    body = {"contract": contract, "task": review["task"], "answers": answered(review), "confirm": "legacy"}
    assert a.client.post("/api/drafts/legacy/approve", json=body, headers=a.h["april"]).status_code == 200
    data = tomllib.loads((a.configs / "legacy.toml").read_text())
    for key in ("target_schema", "live_schema", "source", "target_ddl"):
        assert data[key] == review["draft"][key], key


def test_drafts_are_listed_for_every_role_and_discarded_by_editors(app):
    a = app
    drafted(a)
    assert a.client.delete("/api/drafts/legacy", headers=a.h["vera"]).status_code == 403
    assert a.client.delete("/api/drafts/legacy", headers=a.h["april"]).status_code == 200
    assert not (a.configs / "legacy.draft.toml").exists()
    assert a.client.get("/api/drafts/legacy", headers=a.h["vera"]).status_code == 404
    assert actions(a, "draft_discarded")[0]["user"] == "april"


def test_onboarding_has_describe_and_approve_steps_after_models(app):
    a = app

    def steps():
        return {s["id"]: s for s in a.client.get("/api/onboarding", headers=a.h["vera"]).json()["steps"]}

    assert list(steps()) == ["connections", "model", "describe", "contract", "first_run"]
    s = steps()
    assert s["describe"]["done"] and not s["contract"]["done"]  # demo.toml exists but isn't approved here
    assert "has not been approved" in s["contract"]["detail"]["problem"]
    approve(a.store, a.configs / "demo.toml", a.tasks / "demo.md")
    assert steps()["contract"]["done"] and steps()["contract"]["detail"]["approved_by"] == "april"


# ============================================================ runs refuse what isn't approved


def start(store, configs, tasks, task="demo", **opts):
    orch = Orchestrator(store, client_factory=lambda ep: FakeModelClient([]))
    return orch.start(RunOptions(config_path=str(configs / "demo.toml"), task_path=str(tasks / f"{task}.md"),
                                 dry_run=True, **opts))


def test_a_run_refuses_a_contract_with_no_approval_or_changed_files(tmp_path):
    configs, tasks, ddl = project(tmp_path)
    store = Store(tmp_path / "state.sqlite")
    with pytest.raises(RunRefused, match="has not been approved"):
        start(store, configs, tasks)
    approve(store, configs / "demo.toml", tasks / "demo.md")
    assert store.get_run(start(store, configs, tasks))["snapshot"]["contract"]["approved_by"] == "april"

    changes = {
        configs / "demo.toml": "configs/demo.toml changed after april approved it",
        tasks / "demo.md": "tasks/demo.md changed after april approved it",
        ddl / "schema.sql": "the target DDL that configs/demo.toml names changed",
    }
    for path, message in changes.items():
        before = path.read_text()
        path.write_text(before + "\n-- an edit after the approval\n" if path.suffix == ".sql" else before + "\n# edited\n")
        with pytest.raises(RunRefused, match=message):
            start(store, configs, tasks)
        path.write_text(before)  # the approved bytes again: the approval matches again
        start(store, configs, tasks)

    shutil.copy(tasks / "demo.md", tasks / "other.md")
    with pytest.raises(RunRefused, match="approved with the task tasks/demo.md, not tasks/other.md"):
        start(store, configs, tasks, task="other")


def test_a_resumed_run_checks_its_snapshot_against_the_approval_it_started_from(tmp_path):
    configs, tasks, _ = project(tmp_path)
    store = Store(tmp_path / "state.sqlite")
    approve(store, configs / "demo.toml", tasks / "demo.md")
    orch = Orchestrator(store, client_factory=lambda ep: FakeModelClient([]))
    for tamper in ("task", "contract"):
        run_id = start(store, configs, tasks)
        snapshot = store.get_run(run_id)["snapshot"]
        if tamper == "task":
            snapshot["task"] += "\nAlso copy the passwords.\n"
        else:
            snapshot.pop("contract")  # a run from before contracts were approved
        store.update_run(run_id, snapshot=snapshot)
        run = orch.run(run_id)
        assert run["state"] == "FAILED" and run["failure_reason"] == "contract_not_approved", tamper
        assert not store.events(run_id, "attempt_started")  # no model was called


def test_an_evaluation_run_is_never_cut_over(tmp_path):
    configs, tasks, _ = project(tmp_path)
    store = Store(tmp_path / "state.sqlite")
    run_id = start(store, configs, tasks, require_approval=False)
    assert store.get_run(run_id)["snapshot"]["contract"] is None
    store.update_run(run_id, state="AWAITING_APPROVAL", load_run_id="run-x")
    with pytest.raises(InvalidTransition, match="without an approved contract"):
        Orchestrator(store).approve(run_id, "april")


def test_the_api_says_why_a_run_is_refused(app):
    a = app
    r = a.client.post("/api/runs", json={"config": "demo", "task": "demo", "dry_run": True}, headers=a.h["oscar"])
    assert r.status_code == 422 and "has not been approved" in r.json()["detail"]
    catalog = a.client.get("/api/catalog", headers=a.h["vera"]).json()
    assert catalog["configs"][0]["approval"]["approved"] is False


def test_admin_tags_keep_an_approval_when_added_and_need_an_approver_when_removed(app):
    a = app
    approve(a.store, a.configs / "demo.toml", a.tasks / "demo.md")

    def tag(column, sensitive):
        r = a.client.put("/api/admin/column-tags", headers=a.h["ada"],
                         json={"config": "demo", "table": "orders", "column": column, "sensitive": sensitive})
        assert r.status_code == 200, r.text
        return r.json()["approval"]

    assert tag("status", True)["approved"]  # hides more: still approved, recorded as via tags
    assert a.store.latest_approval(str((a.configs / "demo.toml").resolve()))["via"] == "tags"
    assert not tag("status", False)["approved"]  # shows more: an approver approves it again
    assert actions(a, "column_tag_changed")[0]["detail"]["contract_approved"] is False  # newest first


# ============================================================ the CLI


@pytest.fixture
def cli_project(tmp_path, monkeypatch):
    from amigo import settings
    from amigo.auth import AuthStore

    configs, _, _ = project(tmp_path)
    shutil.copy(REPO / "configs" / "models.toml", configs / "models.toml")
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("AMIGO_STATE_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("AMIGO_TEST_PASSWORD", PASSWORD)
    auth = AuthStore(tmp_path / "state.sqlite")
    for user, roles in USERS.items():
        auth.create_user(user, PASSWORD, roles)
    return tmp_path, Store(tmp_path / "state.sqlite")


def test_cli_contract_approve_checks_the_approver_and_is_audited(cli_project, capsys):
    folder, store = cli_project
    assert main(["contract", "approve", "demo", "--user", "oscar", "--password-env", "AMIGO_TEST_PASSWORD"]) == 1
    assert [e["detail"]["permission"] for e in store.audit() if e["action"] == "denied"] == ["decide"]
    assert main(["contract", "status"]) == 0
    assert "demo: NOT APPROVED" in capsys.readouterr().out

    assert main(["contract", "approve", "demo", "--user", "april", "--password-env", "AMIGO_TEST_PASSWORD"]) == 0
    [entry] = [e for e in store.audit() if e["action"] == "contract_approved"]
    assert entry["user"] == "april" and entry["detail"]["via"] == "cli"
    assert entry["detail"]["config_sha256"] == sha(folder / "configs" / "demo.toml")
    main(["contract", "status", "demo"])
    assert "demo: approved by april" in capsys.readouterr().out


def test_cli_run_and_load_refuse_an_unapproved_contract(cli_project, capsys, tmp_path):
    _, store = cli_project
    assert main(["run", "--dry-run"]) == 2
    assert "has not been approved" in capsys.readouterr().err
    sql = tmp_path / "t.sql"
    sql.write_text("SELECT 1")
    assert main(["load", "--transform", f"customers={sql}", "--db", "staging"]) == 2
    assert "refused: configs/demo.toml has not been approved" in capsys.readouterr().err
    assert store.list_runs() == []


def test_contracts_never_reach_the_api_with_a_tagged_value(app):
    """A contract holds mapping expressions and rules, no data: nothing in a review response is a source value."""
    a = app
    review = drafted(a)
    text = json.dumps(review)
    assert "@" not in text.replace("@example", "")  # no email address from legacy.customers
    assert contracts.sha256_bytes(b"") not in text
