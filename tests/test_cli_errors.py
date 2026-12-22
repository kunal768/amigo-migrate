"""The CLI reports errors a user can fix (connections, configs, refusals) in one line with a hint, and
shows a traceback only with --debug or AMIGO_DEBUG=1, or for an unexpected error (a bug)."""

import pytest

from amigo import cli
from amigo.cli import main

NOWHERE = "postgresql://amigo_reader:x@127.0.0.1:1/amigo?connect_timeout=1"


def one_line(capsys) -> str:
    err = capsys.readouterr().err.strip()
    assert "Traceback" not in err and len(err.splitlines()) == 1, err
    return err


def test_a_database_that_is_down_is_one_line_with_a_hint(monkeypatch, capsys):
    monkeypatch.delenv("AMIGO_DEBUG", raising=False)
    monkeypatch.setenv("STAGING_READ_DSN", NOWHERE)
    assert main(["status", "run-nope", "--db", "staging"]) == 2
    err = one_line(capsys)
    assert err.startswith("amigo status: couldn't connect to a database") and "docker compose up -d --wait" in err


def test_an_invalid_config_is_one_line(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("AMIGO_DEBUG", raising=False)
    bad = tmp_path / "bad.toml"
    bad.write_text('name = "x"\n[[tables]]\nname = "t"\n')  # no source_table, no columns
    sql = tmp_path / "t.sql"
    sql.write_text("SELECT 1")
    assert main(["load", "--config", str(bad), "--transform", f"t={sql}", "--db", "staging"]) == 2
    assert "invalid config" in one_line(capsys)

    broken = tmp_path / "broken.toml"
    broken.write_text("name = \n")
    assert main(["load", "--config", str(broken), "--transform", f"t={sql}", "--db", "staging"]) == 2
    assert "doesn't parse" in one_line(capsys)


def test_a_missing_file_is_one_line(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("AMIGO_DEBUG", raising=False)
    assert main(["load", "--transform", f"t={tmp_path / 'nope.sql'}", "--db", "staging"]) == 2
    assert "no such file" in one_line(capsys)


def test_debug_shows_the_traceback(monkeypatch):
    monkeypatch.setenv("STAGING_READ_DSN", NOWHERE)
    import psycopg

    with pytest.raises(psycopg.OperationalError):
        main(["--debug", "status", "run-nope", "--db", "staging"])
    monkeypatch.setenv("AMIGO_DEBUG", "1")
    with pytest.raises(psycopg.OperationalError):
        main(["status", "run-nope", "--db", "staging"])


def test_an_unexpected_error_keeps_its_traceback(monkeypatch):
    """A bug in Amigo is not dressed up as a user error."""
    monkeypatch.delenv("AMIGO_DEBUG", raising=False)

    def boom(args):
        raise ZeroDivisionError("a bug")

    monkeypatch.setitem(cli.COMMANDS, "status", boom)
    with pytest.raises(ZeroDivisionError):
        main(["status", "run-x"])


def test_an_engine_refusal_is_one_line(monkeypatch, capsys):
    from amigo.engine.runner import EngineError

    monkeypatch.delenv("AMIGO_DEBUG", raising=False)

    def refuse(run_id, db="target"):
        raise EngineError("only an interrupted (loading) run can be abandoned: run-x")

    monkeypatch.setattr("amigo.engine.runner.abandon", refuse)
    assert main(["abandon", "run-x"]) == 2
    err = one_line(capsys)
    assert "only an interrupted (loading) run can be abandoned" in err and "amigo status" in err


# ------------------------------------------------------------ amigo reject: the run page's Reject, from the CLI

PASSWORD = "correct horse battery"


@pytest.fixture
def state(tmp_path, monkeypatch):
    from amigo.auth import AuthStore
    from amigo.orchestrator.store import Store

    db = tmp_path / "state.sqlite"
    monkeypatch.setenv("AMIGO_STATE_DB", str(db))
    monkeypatch.setenv("AMIGO_PW", PASSWORD)
    monkeypatch.delenv("AMIGO_DEBUG", raising=False)
    auth = AuthStore(db)
    auth.create_user("april", PASSWORD, ["approver"])
    auth.create_user("oscar", PASSWORD, ["operator"])
    rejected = []
    monkeypatch.setattr("amigo.cutover.reject", lambda run_id, db="target": rejected.append((run_id, db)))
    return auth, Store(db), rejected


def reject_as(user, run_id="run-abc", *extra):
    return main(["reject", run_id, "--reason", "totals look wrong", "--user", user, "--password-env", "AMIGO_PW", *extra])


def actions(store):
    return [(a["user"], a["role"], a["action"], a["run_id"]) for a in reversed(store.audit())]


def test_amigo_reject_needs_an_approver_and_is_audited_like_the_run_page(state, capsys):
    """Decision (docs/findings/pivot-log.md, milestone 1): a verified `amigo load` waits for a person's
    decision, so a new `amigo load` never clears it; `amigo cutover` or `amigo reject` does."""
    auth, store, rejected = state
    assert reject_as("oscar") == 1  # an operator can't decide
    assert "approver" in capsys.readouterr().err and rejected == []
    assert reject_as("april", "run-abc", "--db", "staging") == 0
    assert rejected == [("run-abc", "staging")] and "a new load can start" in capsys.readouterr().out
    assert actions(store) == [("oscar", "operator", "login", None),
                              ("oscar", "operator", "denied", "run-abc"),
                              ("april", "approver", "login", None),
                              ("april", "approver", "rejected", "run-abc")]
    entry = store.audit()[0]["detail"]
    assert entry["reason"] == "totals look wrong" and entry["via"] == "cli"
    open_sessions = auth._q("SELECT count(*) FROM tokens WHERE kind = 'session' AND revoked_at IS NULL")[0][0]
    assert open_sessions == 0  # each command signs in once and leaves no session behind


def test_amigo_reject_refuses_a_wrong_password(state, monkeypatch, capsys):
    _, store, rejected = state
    monkeypatch.setenv("AMIGO_PW", "not the password")
    assert reject_as("april") == 1
    assert "invalid username or password" in capsys.readouterr().err and rejected == []
    assert actions(store) == [("april", "-", "login_failed", None)]


def test_amigo_reject_on_an_orchestrated_run_keeps_separation_of_duties(state, monkeypatch, capsys):
    from amigo import cli

    auth, store, _ = state
    calls = []

    class Orch:
        def __init__(self, started_by):
            self.store = type("S", (), {"get_run": lambda _, run_id: {"id": run_id, "started_by": started_by}})()

        def reject(self, run_id, by, reason):
            calls.append((run_id, by, reason))
            return {"id": run_id, "config_hash": "c0ffee"}

    auth.set_setting("separation_of_duties", True)
    monkeypatch.setattr(cli, "_orchestrator", lambda: Orch("april"))
    assert reject_as("april", "mig-1") == 1 and calls == []
    assert "separation of duties" in capsys.readouterr().err
    monkeypatch.setattr(cli, "_orchestrator", lambda: Orch("oscar"))
    assert reject_as("april", "mig-2") == 0 and calls == [("mig-2", "april", "totals look wrong")]
    assert [a[2:] for a in actions(store) if a[2] != "login"] == [("denied", "mig-1"), ("rejected", "mig-2")]
    assert store.audit()[0]["detail"] == {"reason": "totals look wrong", "config_hash": "c0ffee", "via": "cli"}


# ------------------------------------------------------------ amigo cutover: the run page's Approve, from the CLI


@pytest.fixture
def cut(state, monkeypatch):
    """`state`, with the engine's cutover recorded instead of run (the engine tests run the real one)."""
    from amigo import cli

    calls = []
    monkeypatch.setattr("amigo.cutover.cutover", lambda run_id, by, db="target": calls.append((run_id, by, db)))
    monkeypatch.setattr(cli, "_schema_names", lambda run_id, db: ("app", "app_prev", "app_next"))
    return (*state, calls)


def cutover_as(user, run_id="run-abc", *extra, flag="--user"):
    return main(["cutover", run_id, flag, user, "--password-env", "AMIGO_PW", *extra])


def test_amigo_cutover_needs_an_approver_and_is_audited_like_the_run_page(cut, capsys):
    _, store, _, calls = cut
    assert cutover_as("oscar") == 1  # an operator can't approve
    assert "approver" in capsys.readouterr().err and calls == []
    assert cutover_as("april", "run-abc", "--db", "staging") == 0
    assert calls == [("run-abc", "april", "staging")]  # the signed-in user is recorded as the approver
    assert "approved by april" in capsys.readouterr().out
    assert actions(store) == [("oscar", "operator", "login", None), ("oscar", "operator", "denied", "run-abc"),
                              ("april", "approver", "login", None), ("april", "approver", "approved", "run-abc")]
    assert store.audit()[0]["detail"] == {"load_run_id": "run-abc", "db": "staging", "via": "cli"}


def test_amigo_cutover_refuses_a_wrong_password_and_checks_the_old_flag_too(cut, monkeypatch, capsys):
    _, store, _, calls = cut
    monkeypatch.setenv("AMIGO_PW", "not the password")
    assert cutover_as("april") == 1
    assert cutover_as("april", flag="--approved-by") == 1  # the old flag is an alias: it signs in too
    assert "invalid username or password" in capsys.readouterr().err and calls == []
    assert actions(store) == [("april", "-", "login_failed", None)] * 2
    assert main(["cutover", "run-abc", "--approved-by", "Someone Else", "--password-env", "AMIGO_PW"]) == 1
    assert calls == []  # a name that isn't an Amigo user can't approve


def test_amigo_cutover_on_an_orchestrated_run_keeps_separation_of_duties(cut, monkeypatch, capsys):
    from amigo import cli

    auth, store, _, _ = cut
    approved = []

    class Orch:
        def __init__(self, started_by):
            self.store = type("S", (), {"get_run": lambda _, run_id: {"id": run_id, "started_by": started_by,
                                                                      "config_hash": "c0ffee"}})()

        def approve(self, run_id, by):
            approved.append((run_id, by))
            return {"id": run_id, "load_run_id": "run-load", "config_hash": "c0ffee"}

    auth.set_setting("separation_of_duties", True)
    monkeypatch.setattr(cli, "_orchestrator", lambda: Orch("april"))
    assert cutover_as("april", "mig-1") == 1 and approved == []
    assert "separation of duties" in capsys.readouterr().err
    monkeypatch.setattr(cli, "_orchestrator", lambda: Orch("oscar"))
    assert cutover_as("april", "mig-2") == 0 and approved == [("mig-2", "april")]
    assert [a[2:] for a in actions(store) if a[2] != "login"] == [("denied", "mig-1"), ("approved", "mig-2")]
    assert store.audit()[0]["detail"] == {"load_run_id": "run-load", "config_hash": "c0ffee", "via": "cli"}


def test_a_refused_cutover_is_audited(state, monkeypatch, capsys):
    """The engine refuses (app_prev exists, the run isn't verified...): audited as approve_refused, one line."""
    from amigo.cutover import CutoverError

    _, store, _ = state

    def refuse(run_id, by, db="target"):
        raise CutoverError("app_prev already exists: discard it or roll back first")

    monkeypatch.setattr("amigo.cutover.cutover", refuse)
    assert cutover_as("april") == 2
    assert "app_prev already exists" in one_line(capsys)
    entry = store.audit()[0]
    assert (entry["action"], entry["user"], entry["role"]) == ("approve_refused", "april", "approver")
    assert entry["detail"]["reason"].startswith("app_prev already exists") and entry["detail"]["via"] == "cli"
