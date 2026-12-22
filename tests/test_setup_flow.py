"""Setting an install up from the UI (issue #54): connections and model keys saved to the project's
.env and never shown back, Test buttons that say what works, a checklist of what is missing, and
clear answers (never a 500) when something isn't set up yet."""

import json
import os
import stat

import pytest
from psycopg.conninfo import conninfo_to_dict

from amigo import settings
from amigo.models.base import Completion, ModelError, ToolCall
from tests.test_api import USERS, env  # noqa: F401  (fixture)

ALL_SLOTS = ("SOURCE_DSN", "SOURCE_MONGODB_URI", "STAGING_DSN", "STAGING_READ_DSN", "TARGET_READ_DSN",
             "TARGET_WRITE_DSN")


@pytest.fixture
def fresh(env, tmp_path, monkeypatch):  # noqa: F811
    """The API test app, as a new install: nothing set in the environment, and its own .env."""
    saved = {k: os.environ.get(k) for k in ALL_SLOTS}
    for k in ALL_SLOTS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    env.saved_env = saved
    return env


def admin(e):
    return e.as_("ada")


def steps(e):
    return {s["id"]: s for s in e.client.get("/api/onboarding", headers=e.as_("vera")).json()["steps"]}


def test_a_new_install_lists_what_is_missing_and_never_answers_500(fresh):
    s = steps(fresh)
    assert s["connections"]["done"] is False and set(s["connections"]["detail"].values()) == {False}
    assert s["first_run"]["done"] is False
    catalog = fresh.client.get("/api/catalog", headers=fresh.as_("vera"))
    assert catalog.status_code == 200  # no source yet: the form shows no row estimates
    assert all(t["estimated_rows"] is None for c in catalog.json()["configs"] if "tables" in c for t in c["tables"])
    started = fresh.client.post("/api/runs", json={"config": "demo", "task": "demo", "dry_run": True},
                                headers=fresh.as_("oscar"))
    assert started.status_code == 409 and started.json()["detail"]["setup"] is True
    assert "Source (read-only)" in started.json()["detail"]["missing"]
    assert fresh.client.get("/api/runs", headers=fresh.as_("vera")).json() == []  # nothing was started


def test_a_saved_connection_goes_to_env_and_its_password_never_comes_back(fresh):
    r = fresh.client.put("/api/admin/connections/source", headers=admin(fresh),
                         json={"host": "localhost", "port": 5433, "database": "amigo", "user": "amigo_reader",
                               "password": "p@ss word"})
    assert r.status_code == 200, r.text
    assert r.json()["configured"] and r.json()["user"] == "amigo_reader" and "password" not in r.json()
    env_file = settings.PROJECT_ROOT / ".env"
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert conninfo_to_dict(os.environ["SOURCE_DSN"])["password"] == "p@ss word"
    listed = fresh.client.get("/api/admin/connections", headers=admin(fresh)).text
    audit = json.dumps(fresh.app.state.store.audit())
    assert "p@ss" not in listed and "p@ss" not in audit
    # a blank password keeps the saved one
    fresh.client.put("/api/admin/connections/source", headers=admin(fresh),
                     json={"host": "localhost", "port": 5433, "database": "amigo", "user": "amigo_reader"})
    assert conninfo_to_dict(os.environ["SOURCE_DSN"])["password"] == "p@ss word"
    assert fresh.client.put("/api/admin/connections/source", headers=fresh.as_("oscar"), json={}).status_code == 403


def test_the_test_button_checks_the_connection_and_that_read_only_roles_are(fresh):
    reader = fresh.saved_env["SOURCE_DSN"]
    writer = fresh.saved_env["STAGING_DSN"]

    def test(slot, dsn):
        return fresh.client.post(f"/api/admin/connections/{slot}/test", json={"url": dsn}, headers=admin(fresh)).json()

    ok = test("source", reader)
    assert ok["ok"] and "read-only" in ok["message"]
    not_read_only = test("source", writer)
    assert not not_read_only["ok"] and "not read-only" in not_read_only["message"]
    assert test("staging", writer)["ok"]
    assert test("target_write", fresh.saved_env["TARGET_WRITE_DSN"])["ok"]
    bad = test("source", "postgresql://amigo_reader@127.0.0.1:5499/amigo")  # nothing listens there
    assert not bad["ok"] and bad["message"].startswith("Couldn't connect")
    assert fresh.client.post("/api/admin/connections/source/test", headers=admin(fresh)).json() == {
        "ok": False, "message": "Not set yet."}


def test_everything_set_makes_the_checklist_ready(fresh):
    for slot, key in (("source", "SOURCE_DSN"), ("staging", "STAGING_DSN"), ("staging_read", "STAGING_READ_DSN"),
                      ("target_read", "TARGET_READ_DSN"), ("target_write", "TARGET_WRITE_DSN")):
        assert fresh.client.put(f"/api/admin/connections/{slot}", json={"url": fresh.saved_env[key]},
                                headers=admin(fresh)).status_code == 200
    s = steps(fresh)
    assert s["connections"]["done"] and s["tables"]["done"]
    body = fresh.client.get("/api/onboarding", headers=fresh.as_("vera")).json()
    # Ready needs a usable model; whether it passed a Test only shows on the checklist.
    usable = not s["model"]["detail"].get("needs_key") and "error" not in s["model"]["detail"]
    assert body["ready"] is usable


def test_the_model_step_is_done_only_after_a_passing_test_of_that_model(fresh):
    fresh.client.put("/api/admin/endpoints/mine", headers=admin(fresh), json={
        "base_url": "http://localhost:1/v1", "model": "m1", "locality": "internal", "context_window": 8000})
    fresh.client.put("/api/admin/default-endpoint", json={"name": "mine"}, headers=admin(fresh))
    assert steps(fresh)["model"]["done"] is False and steps(fresh)["model"]["detail"]["tested"] is False
    fresh.script.append(Completion("", tool_calls=[ToolCall("1", "ping", '{"ok": true}')], latency_s=0.3))
    assert fresh.client.post("/api/admin/endpoints/mine/test", headers=admin(fresh)).json()["ok"]
    assert steps(fresh)["model"]["done"] is True
    fresh.client.put("/api/admin/endpoints/mine", headers=admin(fresh), json={"model": "m2"})
    assert steps(fresh)["model"]["done"] is False  # a different model needs its own test
    fresh.script.append(ModelError("connection_error (ConnectError)", category="connection_error"))
    assert not fresh.client.post("/api/admin/endpoints/mine/test", headers=admin(fresh)).json()["ok"]
    assert fresh.app.state.store is not None and steps(fresh)["model"]["detail"]["tested"] is False
    assert "models_tested" not in fresh.client.get("/api/admin/settings", headers=admin(fresh)).json()


def test_a_model_key_is_saved_once_and_never_shown(fresh):
    r = fresh.client.put("/api/admin/endpoints/hosted_test", headers=admin(fresh), json={
        "base_url": "https://example.invalid/v1", "model": "m", "locality": "external", "context_window": 8000})
    assert r.status_code == 200, r.text
    listed = fresh.client.get("/api/admin/endpoints", headers=admin(fresh)).json()["endpoints"]["hosted_test"]
    assert listed["key_set"] is False
    r = fresh.client.post("/api/admin/endpoints/hosted_test/key", json={"key": "sk-secret-123"}, headers=admin(fresh))
    assert r.status_code == 200 and r.json()["api_key_env"] == "AMIGO_HOSTED_TEST_KEY"
    assert os.environ.pop("AMIGO_HOSTED_TEST_KEY") == "sk-secret-123"
    for text in (fresh.client.get("/api/admin/endpoints", headers=admin(fresh)).text,
                 json.dumps(fresh.app.state.store.audit())):
        assert "sk-secret" not in text
    assert "AMIGO_HOSTED_TEST_KEY=sk-secret-123" in (settings.PROJECT_ROOT / ".env").read_text()


def test_the_model_test_reports_answers_tool_calls_and_failures(fresh):
    def run():
        return fresh.client.post("/api/admin/endpoints/stub/test", headers=admin(fresh)).json()

    fresh.client.put("/api/admin/endpoints/stub", headers=admin(fresh), json={
        "base_url": "http://localhost:1/v1", "model": "m", "locality": "internal", "context_window": 8000})
    fresh.script.append(Completion("", tool_calls=[ToolCall("1", "ping", '{"ok": true}')], latency_s=0.3))
    ok = run()
    assert ok["ok"] and "made a tool call" in ok["message"]
    fresh.script.append(Completion("hello", latency_s=0.2))
    no_call = run()
    assert not no_call["ok"] and "didn't make the tool call" in no_call["message"]
    fresh.script.append(ModelError("connection_error (ConnectError)", category="connection_error"))
    down = run()
    assert not down["ok"] and "didn't answer" in down["message"]


def test_the_default_model_can_be_changed(fresh):
    fresh.client.put("/api/admin/endpoints/other", headers=admin(fresh), json={
        "base_url": "http://localhost:1/v1", "model": "m", "locality": "internal", "context_window": 8000})
    r = fresh.client.put("/api/admin/default-endpoint", json={"name": "other"}, headers=admin(fresh))
    assert r.status_code == 200
    assert steps(fresh)["model"]["detail"]["default_endpoint"] == "other"
    assert fresh.client.put("/api/admin/default-endpoint", json={"name": "nope"},
                            headers=admin(fresh)).status_code == 400
