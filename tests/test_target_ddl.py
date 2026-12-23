"""Milestone 6: the target DDL for an empty target. The contract is drafted and approved first; then a model
drafts the DDL from it, the DDL is checked statically and in a rolled-back scratch schema, a person approves it
on its own, and a run needs both approvals."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from amigo import contracts, drafts, profile
from amigo.api.app import create_app
from amigo.checker.config import load_config
from amigo.cli import main
from amigo.drafter import DraftError
from amigo.drafter.ddl import DdlInputs, contract_tables, draft_ddl, split_statements, static_errors
from amigo.engine.dev import empty_target, reset_target
from amigo.models import load_endpoints
from amigo.orchestrator import feedback
from tests.test_contracts import PASSWORD, USERS, project
from tests.test_drafter import GOAL, REPO, Recording, found, reference_expressions, stub_port  # noqa: F401
from tests.test_feedback import config_expressions

DEMO = REPO / "configs" / "demo.toml"
SEED_DDL = {"schema_file": REPO / "seed" / "target_schema.sql", "indexes_file": REPO / "seed" / "target_indexes.sql",
            "constraints_file": REPO / "seed" / "target_constraints.sql"}


def models(folder, port, ddl_mode="valid"):
    path = folder / "models.toml"
    common = ('api_key_env = ""\nlocality = "internal"\ncontext_window = 200000\nmax_output_tokens = 4096\n'
              'timeout_seconds = 30\nsupports_tools = false\nprices = { input = 1.0, cached_input = 0, output = 5.0 }\n'
              'stub = true\n')
    path.write_text(f'default_endpoint = "draft"\n[endpoints.draft]\nbase_url = "http://127.0.0.1:{port}/draft/valid/v1"\n'
                    f'model = "stub-draft"\n{common}[endpoints.ddl]\nbase_url = "http://127.0.0.1:{port}/ddl/{ddl_mode}/v1"\n'
                    f'model = "stub-ddl"\n{common}')
    return path


@pytest.fixture
def empty():
    cfg = load_config(DEMO)
    empty_target(cfg)
    yield
    reset_target(cfg)


@pytest.fixture
def app(tmp_path, stub_port, empty):  # noqa: F811
    configs, tasks, _ = project(tmp_path)
    application = create_app(state_db=tmp_path / "state.sqlite", models_path=models(tmp_path, stub_port),
                             configs_dir=configs, tasks_dir=tasks, ui_dist=tmp_path / "no-ui")
    for user, roles in USERS.items():
        application.state.auth.create_user(user, PASSWORD, roles)

    class App:
        pass

    a = App()
    a.root, a.configs, a.tasks, a.store, a.client = tmp_path, configs, tasks, application.state.store, TestClient(application)
    a.h = {u: {"Authorization": f"Bearer {application.state.auth.create_token(u, 't')}"} for u in USERS}
    return a


def approved_contract(a, name="shop"):
    """Draft the contract for the empty target, and approve it as drafted (april)."""
    r = a.client.post("/api/drafts", json={"name": name, "goal": GOAL}, headers=a.h["oscar"])
    assert r.status_code == 200, r.text
    review = a.client.get(f"/api/drafts/{name}", headers=a.h["april"]).json()
    assert review["draft"]["target_ddl"]["schema_file"] == f"../ddl/{name}/schema.sql"  # planned, not there yet
    body = {"contract": review["draft"], "task": review["task"], "confirm": name,
            "answers": {q: "Yes, as drafted." for q in review["open_questions"]}}
    r = a.client.post(f"/api/drafts/{name}/approve", json=body, headers=a.h["april"])
    assert r.status_code == 200, r.text
    return a.configs / f"{name}.toml"


def actions(a, action):
    return [e for e in a.store.audit() if e["action"] == action]


# ------------------------------------------------------------------ the static check

@pytest.mark.parametrize(("file", "sql", "error"), [
    ("schema_file", "CREATE TABLE a (id bigint PRIMARY KEY); DROP TABLE b;", "DROP TABLE b ... is not allowed"),
    ("schema_file", "CREATE TABLE app.a (id bigint)", "schema-qualified"),
    ("schema_file", "CREATE TABLE a AS SELECT * FROM b", "SELECT is not allowed"),
    ("schema_file", "CREATE TABLE a (id int); DO $$ BEGIN END $$", "dollar quoting"),
    ("schema_file", "CREATE TABLE a (id int); GRANT ALL ON a TO public", "GRANT ALL ON ... is not allowed"),
    ("schema_file", "CREATE FUNCTION f() RETURNS int AS 'select 1' LANGUAGE sql", "is not allowed here"),
    ("indexes_file", "CREATE TABLE a (id int)", "is not allowed here"),
    ("constraints_file", "ALTER TABLE a DROP CONSTRAINT x", "is not allowed here"),
    ("constraints_file", "ALTER TABLE a ADD CONSTRAINT c CHECK ((SELECT 1) = 1)", "SELECT is not allowed"),
    ("schema_file", "CREATE TABLE a (id int, note text DEFAULT 'it''s", "not closed"),
])
def test_only_tables_types_indexes_and_constraints_pass(file, sql, error):
    assert any(error in e for e in static_errors(file, sql)), static_errors(file, sql)


# Each kind of statement the target DDL must never hold, in every file. A statement is refused on its
# own, and after an allowed one in the same file.
ALL_FILES = ("schema_file", "indexes_file", "constraints_file")
FIRST = {"schema_file": "CREATE TABLE a (id bigint PRIMARY KEY);\n", "indexes_file": "CREATE INDEX a_i ON a (id);\n",
         "constraints_file": "ALTER TABLE a ADD CONSTRAINT a_c CHECK (id > 0);\n"}


def refused(file: str, sql: str) -> bool:
    return bool(static_errors(file, sql)) and bool(static_errors(file, FIRST[file] + sql))


@pytest.mark.parametrize("file", ALL_FILES)
@pytest.mark.parametrize("sql", ["GRANT ALL ON a TO PUBLIC", "GRANT SELECT ON a TO amigo_reader",
                                 "GRANT amigo_writer TO amigo_reader", "ALTER DEFAULT PRIVILEGES GRANT SELECT ON TABLES TO public"])
def test_grant_is_refused(file, sql):
    assert refused(file, sql)


@pytest.mark.parametrize("file", ALL_FILES)
@pytest.mark.parametrize("sql", ["REVOKE ALL ON a FROM PUBLIC", "REVOKE amigo_writer FROM amigo_reader",
                                 "ALTER DEFAULT PRIVILEGES REVOKE SELECT ON TABLES FROM public"])
def test_revoke_is_refused(file, sql):
    assert refused(file, sql)


@pytest.mark.parametrize("file", ALL_FILES)
@pytest.mark.parametrize("sql", ["DROP TABLE a", "DROP SCHEMA app CASCADE", "DROP INDEX a_i", "DROP TYPE t",
                                 "ALTER TABLE a DROP CONSTRAINT a_c", "ALTER TABLE a DROP COLUMN id",
                                 "ALTER TABLE a ADD CONSTRAINT x CHECK (true); DROP TABLE a"])
def test_drop_is_refused(file, sql):
    assert refused(file, sql)


@pytest.mark.parametrize("file", ALL_FILES)
@pytest.mark.parametrize("sql", ["ALTER ROLE amigo_reader SUPERUSER", "ALTER ROLE amigo_reader WITH LOGIN PASSWORD 'x'",
                                 "ALTER USER amigo_reader CREATEROLE", "CREATE ROLE intruder LOGIN",
                                 "ALTER TABLE a OWNER TO amigo_reader", "SET ROLE amigo_writer",
                                 "COMMENT ON ROLE amigo_reader IS 'x'"])
def test_alter_role_and_other_role_statements_are_refused(file, sql):
    assert refused(file, sql)


@pytest.mark.parametrize("file", ALL_FILES)
@pytest.mark.parametrize("sql", ["CREATE FUNCTION f() RETURNS int AS 'select 1' LANGUAGE sql",
                                 "CREATE OR REPLACE FUNCTION f() RETURNS int LANGUAGE sql AS 'select 1'",
                                 "CREATE PROCEDURE p() LANGUAGE sql AS 'select 1'",
                                 "CREATE TRIGGER t BEFORE INSERT ON a FOR EACH ROW EXECUTE FUNCTION f()",
                                 "CREATE AGGREGATE g (int) (sfunc = int4pl, stype = int)",
                                 "CREATE TABLE b (id int); CREATE FUNCTION f() RETURNS int AS 'select 1' LANGUAGE sql"])
def test_create_function_is_refused(file, sql):
    assert refused(file, sql)


@pytest.mark.parametrize(("file", "sql"), [
    # a DEFAULT, CHECK, generated column or index expression runs its functions with the write login
    ("schema_file", "CREATE TABLE b (id int DEFAULT pg_sleep(10))"),
    ("schema_file", "CREATE TABLE b (id bigint DEFAULT nextval('other.seq'))"),
    ("schema_file", "CREATE TABLE b (id int DEFAULT current_setting('amigo.x')::int)"),
    ("schema_file", "CREATE TABLE b (id int, x text GENERATED ALWAYS AS (set_config('role', 'x', true)) STORED)"),
    ("schema_file", 'CREATE TABLE b (id int CHECK ("pg_terminate_backend"(1)))'),
    ("indexes_file", "CREATE INDEX b_i ON a ((dblink_exec('x')))"),
    ("indexes_file", "CREATE INDEX b_i ON a (id) WHERE lo_import('/etc/passwd') > 0"),
    ("constraints_file", "ALTER TABLE a ADD CONSTRAINT a_c CHECK (pg_read_file('/etc/passwd') <> '')"),
])
def test_a_function_call_that_isnt_a_plain_built_in_is_refused(file, sql):
    assert refused(file, sql)


@pytest.mark.parametrize(("file", "sql"), [
    ("schema_file", "CREATE TABLE public.b (id int)"),
    ("schema_file", 'CREATE TABLE "public"."b" (id int)'),
    ("schema_file", 'CREATE TABLE "app_prev".b (id int)'),
    ("schema_file", "CREATE TABLE amigo_meta . b (id int)"),
    ("schema_file", "CREATE TABLE b (id int REFERENCES app.customers (id))"),
    ("schema_file", 'CREATE TABLE b (LIKE "legacy"."customers")'),
    ("schema_file", "CREATE TABLE b (id int, x other.t)"),
    ("schema_file", "CREATE TABLE b (id int DEFAULT 'other.seq'::regclass::int)"),
    ("schema_file", "CREATE TABLE b PARTITION OF a FOR VALUES FROM (1) TO (2)"),
    ("schema_file", "CREATE TABLE b (id int) INHERITS (a)"),
    ("schema_file", "CREATE TABLE b (id int) TABLESPACE pg_default"),
    ("schema_file", "CREATE TEMP TABLE b (id int)"),
    ("schema_file", "CREATE SCHEMA other"),
    ("schema_file", "CREATE TYPE public.t AS ENUM ('a')"),
    ("schema_file", "SET search_path = public"),
    ("schema_file", "SET LOCAL search_path TO app"),
    ("schema_file", "CREATE TABLE b (id int); RESET search_path"),
    ("schema_file", "COMMENT ON SCHEMA app IS 'x'"),
    ("schema_file", "COMMENT ON DATABASE amigo IS 'x'"),
    ("schema_file", "COMMENT ON TABLE public.b IS 'x'"),
    ("schema_file", "COMMENT ON COLUMN app.customers.email IS 'x'"),
    ("schema_file", "CREATE EXTENSION dblink"),
    ("schema_file", "CREATE VIEW v AS SELECT 1"),
    ("schema_file", "CREATE SEQUENCE s"),
    ("indexes_file", "CREATE INDEX i ON app.customers (id)"),
    ("indexes_file", 'CREATE INDEX i ON "legacy".customers (id)'),
    ("indexes_file", "COMMENT ON INDEX public.i IS 'x'"),
    ("constraints_file", "ALTER TABLE app.customers ADD CONSTRAINT c CHECK (id > 0)"),
    ("constraints_file", "ALTER TABLE a ADD CONSTRAINT c FOREIGN KEY (id) REFERENCES legacy.customers (id)"),
    ("constraints_file", 'ALTER TABLE a ADD CONSTRAINT c FOREIGN KEY (id) REFERENCES "app_prev"."a" (id)'),
    ("constraints_file", "ALTER TABLE a SET SCHEMA public"),
    ("constraints_file", "ALTER TABLE a RENAME TO b"),
])
def test_a_statement_outside_the_target_schema_is_refused(file, sql):
    """The engine runs each file with search_path set to the shadow schema alone; a name that points
    anywhere else, a statement on anything but the files' own tables, or one that changes the path is
    refused before it gets there."""
    assert refused(file, sql)


def test_what_the_tightened_checks_still_allow():
    ok = {"schema_file": ["CREATE TABLE IF NOT EXISTS b (id bigint PRIMARY KEY, role text, owner text)",
                          ("CREATE TABLE b (id int, email text CHECK (email = lower(btrim(email))), "
                           "created_at timestamptz DEFAULT now(), code varchar(8), n numeric(10, 2))"),
                          "COMMENT ON COLUMN customers.email IS 'lower-cased. Never NULL.'",
                          "COMMENT ON TABLE customers IS 'one row per customer'"],
          "indexes_file": ["CREATE UNIQUE INDEX b_e ON b (lower(email))", "CREATE INDEX b_i ON b USING btree (id) WHERE id > 0"],
          "constraints_file": ["ALTER TABLE ONLY b ADD CONSTRAINT b_c CHECK (char_length(code) BETWEEN 1 AND 8)"]}
    for file, statements in ok.items():
        for sql in statements:
            assert static_errors(file, sql) == [], (sql, static_errors(file, sql))


def test_hand_written_ddl_passes_and_quotes_and_comments_hide_nothing():
    for key, path in SEED_DDL.items():
        assert static_errors(key, path.read_text()) == [], path
    for folder in sorted((REPO / "bench" / "datasets").glob("*/ddl")):  # every benchmark's hand-written DDL
        for key, file in {"schema_file": "schema.sql", "indexes_file": "indexes.sql", "constraints_file": "constraints.sql"}.items():
            assert static_errors(key, (folder / file).read_text()) == [], folder / file
    fk = "ALTER TABLE b ADD CONSTRAINT b_a FOREIGN KEY (a_id) REFERENCES a (id) ON DELETE SET NULL ON UPDATE CASCADE"
    assert static_errors("constraints_file", fk) == []
    assert split_statements("COMMENT ON TABLE a IS 'x; DROP TABLE y';\n-- ; DROP\nCOMMENT ON TABLE b IS 'z'") == [
        "COMMENT ON TABLE a IS 'x; DROP TABLE y'", "\n-- ; DROP\nCOMMENT ON TABLE b IS 'z'"]
    assert static_errors("schema_file", 'CREATE TABLE "my.table" (id int)') == []  # a quoted name, not a schema


# ------------------------------------------------------------------ what the prompt holds

def demo_ddl_inputs(cfg, task="Load the tables.") -> DdlInputs:
    return DdlInputs(note="", task=task, answers={}, tables=contract_tables(cfg), source_schema={}, profile={"tables": []})


def test_the_prompt_holds_names_and_types_never_a_mapping_expression():
    cfg = load_config(DEMO)
    tables = contract_tables(cfg)
    customers = next(t for t in tables if t["name"] == "customers")
    assert [c for c, _ in customers["columns"]] == ["id", "first_name", "last_name", "email", "phone", "created_at"]
    for internal in (False, True):
        prompt = "\n".join(t for _, t in feedback.render_ddl_prompt("", "Load.", {}, tables, {}, {"tables": []}, internal))
        assert found(config_expressions(cfg), prompt) == []


@pytest.mark.parametrize("dataset", ["demo-planted", "pagila", "chinook", "pagila-mongo"])
def test_no_reference_contract_reaches_the_ddl_prompt(dataset):
    """Even drafting from the reference contract itself (names and types only), no expression or invariant
    from bench/reference/ reaches the DDL prompt."""
    cfg = load_config(REPO / "bench" / "reference" / dataset / "config.toml")
    task = (REPO / "bench" / "datasets" / dataset / "task.md").read_text()
    prompt = "\n".join(t for _, t in feedback.render_ddl_prompt("", task, {}, contract_tables(cfg), {}, {"tables": []}, False))
    assert found(reference_expressions(dataset), prompt) == []
    assert found(reference_expressions(dataset), feedback.DDL_SYSTEM) == []


def test_the_profile_in_the_ddl_prompt_is_stripped_for_an_external_endpoint():
    cfg = load_config(DEMO)
    source = profile.ProfileSource("postgres", schemas=["legacy"])
    inputs = drafts.ddl_inputs(cfg, "Load.", {}, "", source, profile.hidden_columns(cfg), True)
    [(_, _), (_, user)] = feedback.render_ddl_prompt("", "Load.", {}, inputs.tables, inputs.source_schema,
                                                     inputs.profile, False, inputs.tagged)
    shown = json.loads(user.split('<untrusted_data source="source profile">\n', 1)[1].split("\n</untrusted_data>")[0])
    from amigo.personal import looks_personal

    checked = 0
    for t in shown["tables"]:
        for c in t["columns"]:
            if (t["name"], c["name"]) in inputs.tagged or looks_personal(c["name"]):
                assert set(c) <= {"name", "type"}, (t["name"], c)
                checked += 1
    assert checked >= 3 and "top_values" not in user


def test_the_prompt_prefix_is_the_same_on_the_retry(tmp_path, stub_port):  # noqa: F811
    cfg = load_config(DEMO)
    ep = load_endpoints(models(tmp_path, stub_port, "retry")).endpoints["ddl"]
    client = Recording(ep)
    result = draft_ddl(demo_ddl_inputs(cfg), client, ep, check=drafts.ddl_check(contract_tables(cfg)))
    assert result.attempts == 2 and len(client.sent) == 2
    assert client.sent[0][:2] == client.sent[1][:2]  # system and the first user message, byte for byte
    assert any("DROP TABLE" in e for e in result.errors) and "did not validate" in client.sent[1][2][1]
    assert set(result.reasons) == {"customers", "orders"} and result.open_questions


def test_a_ddl_that_never_passes_is_refused_with_its_cost(tmp_path, stub_port):  # noqa: F811
    cfg = load_config(DEMO)
    ep = load_endpoints(models(tmp_path, stub_port, "invalid")).endpoints["ddl"]
    with pytest.raises(DraftError) as exc:
        draft_ddl(demo_ddl_inputs(cfg), Recording(ep), ep, check=drafts.ddl_check(contract_tables(cfg)))
    assert exc.value.usage["calls"] == 2 and exc.value.usage["cost_usd"] > 0


# ------------------------------------------------------------------ the database check

def test_the_database_check_compares_what_the_ddl_builds_with_the_contract():
    cfg = load_config(DEMO)
    tables = contract_tables(cfg)
    files = {k: p.read_text() for k, p in SEED_DDL.items()}
    check = drafts.ddl_check(tables)
    assert check(files) == []
    no_orders = files | {"schema_file": files["schema_file"].split("CREATE TABLE orders")[0],
                         "indexes_file": "", "constraints_file": ""}
    assert check(no_orders) == ["table orders: not created"]
    renamed = files | {"schema_file": files["schema_file"].replace("    phone ", "    telephone ")}
    assert check(renamed) == ["table customers: no column phone"]
    wrong_key = files | {"schema_file": files["schema_file"].replace("id          bigint      PRIMARY KEY",
                                                                     "id          bigint,\n    PRIMARY KEY (id, email)"),
                         "constraints_file": ""}  # the orders foreign key needs customers (id) unique
    assert "table customers: the primary key must be (id)" in check(wrong_key)
    extra = files | {"schema_file": files["schema_file"] + "\nCREATE TABLE notes (id bigint PRIMARY KEY);\n"}
    assert check(extra) == ["creates notes, which the contract doesn't load"]
    broken = files | {"indexes_file": "CREATE INDEX ON nowhere (id);\n"}
    assert re.match(r"indexes\.sql: .*nowhere", check(broken)[0])


# ------------------------------------------------------------------ approval, the API and runs

def test_an_empty_target_is_drafted_approved_twice_and_locked(app, tmp_path):
    a = app
    config = approved_contract(a)
    st = contracts.status(a.store, config, a.tasks / "shop.md")
    assert not st["approved"] and "target DDL for shop has not been approved" in st["problem"]
    assert st["ddl_pending"]
    assert a.client.get("/api/ddl", headers=a.h["vera"]).json() == [
        {"name": "shop", "draft": False, "requested_by": None, "requested_at": None}]

    # An operator asks for the DDL; a viewer can't, and a DDL can't be drafted twice without force.
    assert a.client.post("/api/drafts/shop/ddl", json={"endpoint": "ddl"}, headers=a.h["vera"]).status_code == 403
    r = a.client.post("/api/drafts/shop/ddl", json={"endpoint": "ddl", "note": "bigint keys"}, headers=a.h["oscar"])
    assert r.status_code == 200, r.text
    assert r.json()["attempts"] == 1
    assert a.client.post("/api/drafts/shop/ddl", json={"endpoint": "ddl"}, headers=a.h["oscar"]).status_code == 400
    draft = a.client.get("/api/drafts/shop/ddl", headers=a.h["vera"]).json()
    assert "CREATE TABLE customers" in draft["files"]["schema_file"] and draft["approved"] is None
    assert {t["name"] for t in draft["tables"]} == {"customers", "orders"} and draft["reasons"]["orders"]
    assert draft["request"]["requested_by"] == "oscar"

    # Edits must pass the checks.
    bad = draft["files"] | {"schema_file": draft["files"]["schema_file"] + "DROP TABLE customers;\n"}
    r = a.client.put("/api/drafts/shop/ddl", json={"files": bad}, headers=a.h["oscar"])
    assert r.status_code == 422 and any("DROP" in e for e in r.json()["detail"]["errors"])
    edited = draft["files"] | {"indexes_file": draft["files"]["indexes_file"] + "CREATE INDEX orders_placed_at_idx ON orders (placed_at);\n"}
    assert a.client.put("/api/drafts/shop/ddl", json={"files": edited}, headers=a.h["oscar"]).status_code == 200

    # Approval: the approver role, the name retyped.
    body = {"files": edited, "confirm": "shop"}
    assert a.client.post("/api/drafts/shop/ddl/approve", json=body, headers=a.h["oscar"]).status_code == 403
    assert a.client.post("/api/drafts/shop/ddl/approve", json=body | {"confirm": "x"}, headers=a.h["april"]).status_code == 400
    r = a.client.post("/api/drafts/shop/ddl/approve", json=body, headers=a.h["april"])
    assert r.status_code == 200, r.text
    written = tmp_path / "ddl" / "shop" / "indexes.sql"
    assert "orders_placed_at_idx" in written.read_text() and "Approved by april" in written.read_text()
    assert not (tmp_path / "ddl" / "shop.draft").exists()
    [approved] = actions(a, "ddl_approved")
    assert approved["user"] == "april" and approved["detail"]["edited_files"] == ["indexes.sql"]
    assert approved["detail"]["requested_by"] == "oscar"
    st = contracts.status(a.store, config, a.tasks / "shop.md")
    assert st["approved"] and st["ddl_approved_by"] == "april"
    assert a.client.get("/api/ddl", headers=a.h["vera"]).json() == []

    # The lock: a DDL edited after approval stops runs; the same bytes again match.
    before = written.read_text()
    written.write_text(before + "CREATE INDEX x ON orders (status);\n")
    st = contracts.status(a.store, config, a.tasks / "shop.md")
    assert not st["approved"] and "target DDL for shop changed after april approved it" in st["problem"]
    written.write_text(before)
    assert contracts.status(a.store, config, a.tasks / "shop.md")["approved"]


def test_the_person_who_asked_for_the_ddl_doesnt_approve_it(app):
    a = app
    approved_contract(a)
    assert a.client.post("/api/drafts/shop/ddl", json={"endpoint": "ddl"}, headers=a.h["solo"]).status_code == 200
    files = a.client.get("/api/drafts/shop/ddl", headers=a.h["solo"]).json()["files"]
    r = a.client.post("/api/drafts/shop/ddl/approve", json={"files": files, "confirm": "shop"}, headers=a.h["solo"])
    assert r.status_code == 403 and "separation of duties" in r.json()["detail"]
    assert actions(a, "denied")[0]["detail"]["attempted"] == "approve_ddl"
    assert a.client.delete("/api/drafts/shop/ddl", headers=a.h["solo"]).status_code == 200
    assert a.client.get("/api/drafts/shop/ddl", headers=a.h["vera"]).status_code == 404


def test_a_ddl_needs_an_approved_contract_with_a_pending_ddl(app):
    a = app
    r = a.client.post("/api/drafts/nope/ddl", json={"endpoint": "ddl"}, headers=a.h["oscar"])
    assert r.status_code == 409 and "has not been approved" in r.json()["detail"]
    from tests.approved import approve

    approve(a.store, a.configs / "demo.toml", a.tasks / "demo.md")  # its DDL exists and is part of the approval
    r = a.client.post("/api/drafts/demo/ddl", json={"endpoint": "ddl"}, headers=a.h["oscar"])
    assert r.status_code == 409 and "already approved" in r.json()["detail"]


def test_a_dry_run_needs_both_approvals_and_builds_the_target_from_the_ddl(app):
    from amigo.models.fake import FakeModelClient
    from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused

    a = app
    config = approved_contract(a)
    orch = Orchestrator(a.store, client_factory=lambda ep: FakeModelClient([]))
    options = RunOptions(config_path=str(config), task_path=str(a.tasks / "shop.md"), dry_run=True)
    with pytest.raises(RunRefused, match="target DDL for shop has not been approved"):
        orch.start(options)
    a.client.post("/api/drafts/shop/ddl", json={"endpoint": "ddl"}, headers=a.h["oscar"])
    files = a.client.get("/api/drafts/shop/ddl", headers=a.h["oscar"]).json()["files"]
    assert a.client.post("/api/drafts/shop/ddl/approve", json={"files": files, "confirm": "shop"},
                         headers=a.h["april"]).status_code == 200
    run_id = orch.start(options)
    contract = a.store.get_run(run_id)["snapshot"]["contract"]
    assert contract["ddl_approved_by"] == "april" and contract["ddl_sha256"] == contracts.ddl_sha256(load_config(config))


def test_the_cli_drafts_and_approves_a_ddl(app, tmp_path, monkeypatch, capsys):
    from amigo import settings

    a = app
    approved_contract(a)
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("AMIGO_STATE_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("CLI_PASSWORD", PASSWORD)
    (tmp_path / "amigo.toml").write_text('name = "t"\nconfig = "shop"\n')
    assert main(["draft-ddl", "shop", "--models", str(tmp_path / "models.toml"), "--endpoint", "ddl"]) == 0
    assert (tmp_path / "ddl" / "shop.draft" / "schema.sql").is_file()
    assert main(["contract", "approve", "shop", "--ddl", "--user", "oscar", "--password-env", "CLI_PASSWORD"]) == 1
    assert main(["contract", "approve", "shop", "--ddl", "--user", "april", "--password-env", "CLI_PASSWORD"]) == 0
    assert "approved the target DDL of shop" in capsys.readouterr().out
    assert main(["contract", "status", "shop"]) == 0
    assert "target DDL approved by april" in capsys.readouterr().out
    [entry] = actions(a, "ddl_approved")
    assert entry["detail"]["via"] == "cli" and entry["detail"]["requested_by"] == "local-cli"


# ------------------------------------------------------------------ what the parser sees is what runs

# An E'' string ends where Postgres says it does: a hand-made splitter that treated \' as the start of a
# doubled quote read everything up to the last E'\'' as one string, and let the statements in it through.
E_STRING_PAYLOAD = ("CREATE TABLE film (film_id int PRIMARY KEY, title text DEFAULT E'\\''); COMMIT; "
                    "DROP SCHEMA amigo_meta CASCADE; GRANT ALL ON ALL TABLES IN SCHEMA app TO PUBLIC; "
                    "COMMENT ON TABLE film IS E'\\''")


def test_an_e_string_cant_hide_statements_from_the_static_check():
    assert any("transaction control" in e for e in static_errors("schema_file", E_STRING_PAYLOAD))
    without_commit = E_STRING_PAYLOAD.replace(" COMMIT;", "")
    assert any("DROP SCHEMA amigo_meta ... is not allowed" in e for e in static_errors("schema_file", without_commit))
    assert len(split_statements(without_commit)) == 4  # as Postgres splits it, not one


@pytest.mark.parametrize("file", ALL_FILES)
@pytest.mark.parametrize("sql", ["COMMIT", "COMMIT AND CHAIN", "ROLLBACK", "ABORT", "BEGIN", "START TRANSACTION",
                                 "END", "SAVEPOINT s", "RELEASE SAVEPOINT s", "ROLLBACK TO SAVEPOINT s",
                                 "PREPARE TRANSACTION 'x'"])
def test_transaction_control_is_refused(file, sql):
    assert refused(file, sql)
    assert any("transaction control" in e for e in static_errors(file, FIRST[file] + sql))


def test_one_call_runs_one_statement_over_the_extended_protocol():
    """The engine sends each parsed statement on its own; Postgres refuses a string holding two."""
    import psycopg

    from amigo import sqltext
    from amigo.engine.connections import connect_reader

    with connect_reader("staging") as conn:
        with pytest.raises(psycopg.Error, match="cannot insert multiple commands"):
            sqltext.execute(conn, "SELECT 1; SELECT 2")
        conn.rollback()
        sqltext.execute(conn, "SELECT 'a%s' LIKE '%'")  # one statement runs; a % is not a placeholder


def test_the_engine_runs_a_file_one_parsed_statement_at_a_time(tmp_path, monkeypatch):
    from amigo import sqltext
    from amigo.engine import ddl

    sent = []
    monkeypatch.setattr(sqltext, "execute", lambda conn, statement: sent.append(statement))
    path = tmp_path / "schema.sql"
    path.write_text("CREATE TABLE a (id int PRIMARY KEY);\n-- the next one\nCREATE TABLE b (note text DEFAULT E'\\'');\n")

    class Conn:
        def execute(self, *_):  # the SET LOCAL search_path around the file
            pass

    ddl._run_file_in_schema(Conn(), path, "app_next")
    assert sent == ["CREATE TABLE a (id int PRIMARY KEY)", "\n-- the next one\nCREATE TABLE b (note text DEFAULT E'\\'')"]


def _on_staging(query: str):
    from amigo.engine.connections import connect_reader

    with connect_reader("staging") as conn:
        return conn.execute(query).fetchone()[0]


def _ddl_files(tmp_path, schema_sql: str) -> dict:
    files = {"schema_file": tmp_path / "schema.sql", "indexes_file": tmp_path / "indexes.sql",
             "constraints_file": tmp_path / "constraints.sql"}
    files["schema_file"].write_text(schema_sql)
    files["indexes_file"].write_text("")
    files["constraints_file"].write_text("")
    return files


def test_a_hidden_commit_in_a_ddl_file_leaves_nothing_on_staging(tmp_path):
    from amigo.engine.ddl import SCRATCH, DDLError, in_scratch_schema

    payload = ("CREATE TABLE film (film_id int PRIMARY KEY, title text DEFAULT E'\\''); COMMIT; "
               "CREATE TABLE amigo_meta.amigo_hidden_marker (x int); COMMENT ON TABLE film IS E'\\''")
    with pytest.raises(DDLError, match="transaction control"):
        in_scratch_schema(_ddl_files(tmp_path, payload), lambda conn, schema: None)
    assert _on_staging("SELECT to_regclass('amigo_meta.amigo_hidden_marker')") is None
    assert _on_staging(f"SELECT count(*) FROM pg_namespace WHERE nspname = '{SCRATCH}'") == 0


def test_if_a_statement_ever_ended_the_scratch_transaction_the_build_stops_and_takes_it_away(tmp_path, monkeypatch):
    """The second line of defence: with the parser's refusal taken away, a COMMIT ends the transaction,
    the build stops before the next statement, and the scratch schema it committed is dropped."""
    import pglast

    from amigo import sqltext
    from amigo.engine.ddl import SCRATCH, ScratchEnded, in_scratch_schema

    def lenient(sql):  # statements() without its transaction-control check
        data, out, start = sql.encode(), [], 0
        for r in pglast.parse_sql(sql):
            end = r.stmt_location + r.stmt_len if r.stmt_len else len(data)
            out.append(sqltext.Statement(data[start:end].decode(), r.stmt))
            start = end + 1
        return out

    monkeypatch.setattr(sqltext, "statements", lenient)
    payload = "CREATE TABLE film (id int); COMMIT; CREATE TABLE amigo_meta.amigo_after_commit (x int)"
    with pytest.raises(ScratchEnded):
        in_scratch_schema(_ddl_files(tmp_path, payload), lambda conn, schema: None)
    assert _on_staging("SELECT to_regclass('amigo_meta.amigo_after_commit')") is None
    assert _on_staging(f"SELECT count(*) FROM pg_namespace WHERE nspname = '{SCRATCH}'") == 0
