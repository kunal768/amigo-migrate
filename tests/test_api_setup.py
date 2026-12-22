"""The first-run setup screen: while no user exists, the one-time code amigo serve prints creates the
first admin (every role) and signs them in. Wrong codes are refused, throttled and audited; the code works
once, and setup is closed for good once any user exists."""

import pytest
from fastapi.testclient import TestClient

from amigo.api.app import create_app
from amigo.auth import SETUP_ROLES, AuthStore
from amigo.cli import first_user_hint

CSRF = {"X-Amigo-Request": "1"}
PASSWORD = "correct horse battery"


@pytest.fixture
def fresh(tmp_path):
    state = tmp_path / "state.sqlite"
    app = create_app(state_db=state, ui_dist=tmp_path / "no-ui")
    return app, TestClient(app), AuthStore(state)


def setup(client, code, username="ana", password=PASSWORD, headers=CSRF):
    return client.post("/api/setup", json={"code": code, "username": username, "password": password},
                       headers=headers)


def test_the_printed_code_creates_the_first_admin_and_signs_them_in(fresh):
    app, client, auth = fresh
    assert client.get("/api/setup").json() == {"needed": True}
    code = auth.new_setup_code()
    r = setup(client, code.lower().replace("-", " "))  # typed loosely: case, spaces and dashes don't matter
    assert r.status_code == 200, r.text
    assert r.json() == {"username": "ana", "roles": sorted(SETUP_ROLES)}
    me = client.get("/api/me")  # the session cookie from setup
    assert me.status_code == 200 and me.json()["username"] == "ana"
    assert client.get("/api/setup").json() == {"needed": False}
    created = [a for a in app.state.store.audit() if a["action"] == "user_created"]
    assert len(created) == 1 and created[0]["detail"]["via"] == "setup screen"
    assert PASSWORD not in str(app.state.store.audit()) and code not in str(app.state.store.audit())


def test_the_code_works_once_and_setup_closes_when_a_user_exists(fresh):
    _, client, auth = fresh
    code = auth.new_setup_code()
    assert setup(client, code).status_code == 200
    second = setup(TestClient(client.app), code, username="eve")
    assert second.status_code == 409 and "already done" in second.json()["detail"]
    assert auth.new_setup_code() is None  # amigo serve prints nothing once a user exists
    assert [u["username"] for u in auth.list_users()] == ["ana"]


def test_a_user_made_on_the_command_line_closes_setup_too(fresh):
    _, client, auth = fresh
    code = auth.new_setup_code()
    auth.create_user("bo", PASSWORD, ["admin"])
    assert setup(client, code).status_code == 409


def test_wrong_or_missing_codes_are_refused_and_audited(fresh):
    app, client, auth = fresh
    assert setup(client, "AAAA-BBBB-CCCC").status_code == 403  # no code printed yet
    auth.new_setup_code()
    r = setup(client, "AAAA-BBBB-CCCC")
    assert r.status_code == 403 and "setup code" in r.json()["detail"]
    assert auth.needs_setup()
    failed = [a for a in app.state.store.audit() if a["action"] == "setup_failed"]
    assert len(failed) == 2 and "AAAA" not in str(failed)


def test_a_restart_prints_a_new_code_and_the_old_one_stops_working(fresh):
    _, client, auth = fresh
    old = auth.new_setup_code()
    new = auth.new_setup_code()
    assert old != new
    assert setup(client, old).status_code == 403
    assert setup(client, new).status_code == 200


def test_tries_are_locked_out_like_logins(fresh):
    _, client, auth = fresh
    code = auth.new_setup_code()
    for _ in range(5):
        assert setup(client, "AAAA-BBBB-CCCC").status_code == 403
    r = setup(client, code)  # even the right code waits out the lockout
    assert r.status_code == 423 and "Retry-After" in r.headers


def test_password_rules_and_the_csrf_header_apply(fresh):
    _, client, auth = fresh
    code = auth.new_setup_code()
    short = setup(client, code, password="short")
    assert short.status_code == 400 and "12 characters" in short.json()["detail"]
    assert setup(client, code, username="  ").status_code == 400
    assert setup(client, code, headers={}).status_code == 403  # a cross-site form can't set the header
    assert auth.needs_setup()
    assert setup(client, code).status_code == 200  # the failures above didn't use up the code


def test_amigo_serve_prints_a_code_until_a_user_exists(tmp_path, monkeypatch):
    monkeypatch.setenv("AMIGO_STATE_DB", str(tmp_path / "state.sqlite"))
    hint = first_user_hint("0.0.0.0", 8000)
    assert "http://127.0.0.1:8000" in hint and "amigo admin create-user" in hint
    code = hint.split("\n\n")[1].strip()
    auth = AuthStore(tmp_path / "state.sqlite")
    assert auth.complete_setup(code, "ana", PASSWORD, "127.0.0.1")[0].username == "ana"
    assert first_user_hint() is None
