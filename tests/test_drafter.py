"""The contract drafter (amigo/drafter/), with the stub model server over real HTTP: a valid draft, an
invalid draft that gets one retry, the independence rules, and what reaches the drafter's prompt."""

import ast
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from amigo import drafts, profile, settings
from amigo.api.app import create_app
from amigo.checker.config import load_config
from amigo.drafter import DraftError, DraftInputs, draft, validate
from amigo.models import load_endpoints
from amigo.models.base import Completion
from amigo.models.openai_compat import OpenAICompatibleClient
from amigo.orchestrator import feedback
from amigo.orchestrator.schema import read_schema
from tests.test_profile import (  # noqa: F401
    TAGGED,
    candidate_strings,
    catalog_names,
    leaked_values,
    pagila,
    source_q,
)

REPO = settings.REPO_ROOT
DDL = REPO / "bench" / "datasets" / "demo-planted" / "ddl"
GOAL = "Move customers and orders into app; amounts in integer cents; orphan orders go to quarantine."


@pytest.fixture(scope="module")
def stub_port():
    spec = importlib.util.spec_from_file_location("stub_model", REPO / "scripts" / "stub_model.py")
    stub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stub)
    server = stub.make_server(0, ["correct"])
    import threading

    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def models_file(folder: Path, port: int, mode: str, locality: str = "external") -> Path:
    path = folder / "models.toml"
    path.write_text(f'''default_endpoint = "stub"
[endpoints.stub]
base_url = "http://127.0.0.1:{port}/draft/{mode}/v1"
model = "stub-draft"
api_key_env = ""
locality = "{locality}"
context_window = 200000
max_output_tokens = 4096
timeout_seconds = 30
supports_tools = false
prices = {{ input = 1.0, cached_input = 0, output = 5.0 }}
stub = true
''')
    return path


class Recording:
    """The real HTTP client, keeping every prompt it sends."""

    def __init__(self, endpoint):
        self.inner, self.sent = OpenAICompatibleClient(endpoint), []

    def complete(self, messages, tools, **kw):
        self.sent.append([(m.role, m.content) for m in messages])
        return self.inner.complete(messages, tools, **kw)


@pytest.fixture(scope="module")
def demo_inputs() -> DraftInputs:
    cfg = load_config(REPO / "configs" / "demo.toml")
    source = profile.ProfileSource("postgres", schemas=["legacy"])
    return drafts.gather(GOAL, source, "app", drafts.ddl_from_folder(DDL), profile.hidden_columns(cfg), False)


def endpoint_for(tmp_path, stub_port, mode, locality="external"):
    models = load_endpoints(models_file(tmp_path, stub_port, mode, locality))
    return models.endpoints["stub"]


# ------------------------------------------------------------------ drafts

def test_a_valid_draft(tmp_path, stub_port, demo_inputs):
    ep = endpoint_for(tmp_path, stub_port, "valid")
    client = Recording(ep)
    result = draft(demo_inputs, client, ep)
    assert result.attempts == 1 and result.errors == [] and len(client.sent) == 1
    assert [t.name for t in result.config.tables] == ["customers", "orders"]
    assert result.config.target_schema == "app_next" and result.config.live_schema == "app"
    every = ([f"tables.{t.name}" for t in result.config.tables]
             + [f"tables.{t.name}.columns.{c.name}" for t in result.config.tables for c in t.columns]
             + [f"tables.{t.name}.quarantine" for t in result.config.tables if t.quarantine]
             + [f"invariants.{i.name}" for i in result.config.invariants])
    assert all(result.reasons.get(k) for k in every), [k for k in every if not result.reasons.get(k)]
    assert result.task.startswith("Migrate legacy.customers") and len(result.open_questions) == 1
    u = result.usage
    assert u["calls"] == 1 and u["input_tokens"] > 1000 and u["output_tokens"] == 300
    assert u["cost_usd"] == pytest.approx(ep.cost_usd(u["input_tokens"], None, u["output_tokens"]))
    sensitive = {c.name for c in result.config.tables[0].columns if c.sensitive}
    assert sensitive == {"email", "phone", "full_name"}  # phone and full_name tagged by Amigo, not the model
    assert set(result.forced_tags) == {"tables.customers.columns.phone", "tables.customers.columns.full_name"}


def test_an_invalid_draft_gets_one_retry_with_the_errors_only(tmp_path, stub_port, demo_inputs):
    ep = endpoint_for(tmp_path, stub_port, "retry")
    client = Recording(ep)
    result = draft(demo_inputs, client, ep)
    assert result.attempts == 2 and len(client.sent) == 2 and result.usage["calls"] == 2
    assert any("missing \"why\"" in e for e in result.errors)
    assert any("columns.1.type" in e or ".type:" in e for e in result.errors)
    assert any("legacy.no_such_table" not in e and "orders.source_table" in e for e in result.errors)
    first, second = client.sent
    assert second[:2] == first  # the prompt prefix is byte-identical across attempts
    retry = second[2][1]
    assert "did not validate" in retry and second[2][0] == "user"
    for leaked in ("no_such_table", "concat_ws", "btrim", "Here is the draft"):
        assert leaked not in retry  # the errors only, never the draft or a value from it
    assert not any(role == "assistant" for role, _ in second)


def test_a_draft_that_never_validates_is_refused_with_its_cost(tmp_path, stub_port, demo_inputs):
    ep = endpoint_for(tmp_path, stub_port, "invalid")
    with pytest.raises(DraftError) as caught:
        draft(demo_inputs, Recording(ep), ep)
    assert caught.value.usage["calls"] == 2 and caught.value.usage["cost_usd"] > 0
    assert caught.value.errors


def test_the_budget_is_checked_before_each_call(tmp_path, stub_port, demo_inputs):
    ep = endpoint_for(tmp_path, stub_port, "valid")
    client = Recording(ep)
    with pytest.raises(DraftError, match="drafting budget"):
        draft(demo_inputs, client, ep, max_cost_usd=0.001)
    assert client.sent == []


class Canned:
    """A client that answers from a list, keeping what it was sent."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def complete(self, messages, tools, **kw):
        self.sent.append([(m.role, m.content) for m in messages])
        return self.answers.pop(0)


def test_an_answer_cut_off_at_the_token_cap_is_not_retried(tmp_path, stub_port, demo_inputs):
    ep = endpoint_for(tmp_path, stub_port, "valid")
    client = Canned(Completion('```json\n{"tables": [', finish_reason="length", input_tokens=100, output_tokens=4096))
    with pytest.raises(DraftError, match="cut off at the endpoint's max_output_tokens") as caught:
        draft(demo_inputs, client, ep)
    assert len(client.sent) == 1
    assert caught.value.usage["finish_reasons"] == ["length"]
    assert caught.value.usage["output_tokens"] == 4096


def test_a_retry_stopped_by_the_budget_keeps_the_errors(tmp_path, stub_port, demo_inputs):
    ep = endpoint_for(tmp_path, stub_port, "valid")
    client = Canned(Completion("no json here", input_tokens=100, output_tokens=200_000))  # $1.0001 spent
    with pytest.raises(DraftError, match="drafting budget") as caught:
        draft(demo_inputs, client, ep, max_cost_usd=1.01)
    assert len(client.sent) == 1
    assert caught.value.errors  # what was wrong with the draft, not lost to the budget refusal


def test_drafted_tags_are_a_floor(demo_inputs):
    answer = json.loads((REPO / "tests" / "fixtures" / "draft_demo.json").read_text())
    for c in answer["tables"][0]["columns"]:
        c.pop("sensitive", None)
    inputs = DraftInputs(**{**demo_inputs.__dict__, "tagged": {("legacy.orders", "status")}})
    result = validate("```json\n" + json.dumps(answer) + "\n```", inputs)
    tags = {(t.name, c.name) for t in result.config.tables for c in t.columns if c.sensitive}
    assert tags == {("customers", "email"), ("customers", "phone"), ("customers", "full_name"), ("orders", "status")}
    assert ("customers", "id") not in tags  # a key is never tagged


# ------------------------------------------------------------------ independence

def imports(folder: Path) -> set[str]:
    found = set()
    for path in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                found |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module)
    return found


def test_the_drafter_is_independent_of_the_agent_and_the_checker():
    drafter = imports(REPO / "amigo" / "drafter")
    assert not any(m == "amigo.agent" or m.startswith("amigo.agent.") for m in drafter)
    assert {m for m in drafter if m.startswith("amigo.checker")} <= {"amigo.checker.config"}
    for other in ("agent", "checker"):
        assert not any(m.startswith("amigo.drafter") for m in imports(REPO / "amigo" / other)), other


def test_the_drafter_does_no_file_io():
    code = "\n".join(p.read_text() for p in (REPO / "amigo" / "drafter").rglob("*.py"))
    for call in ("open(", ".read_text(", ".write_text(", ".read_bytes(", ".write_bytes(", ".mkdir(", "os.", "shutil"):
        assert call not in code, call


# ------------------------------------------------------------------ what reaches the drafter's prompt

def schema_words(schemas: list[str]) -> set[str]:
    """Catalog text the schema part of a prompt may hold: enum labels and constraint definitions are schema,
    as the transform agent already sees them (read_schema)."""
    words = set()
    with psycopg.connect(settings.source_dsn(), autocommit=True) as conn:
        for schema in schemas:
            s = read_schema(conn, schema)
            words |= {label for labels in s["enums"].values() for label in labels}
            words |= candidate_strings({"c": [c for t in s["tables"].values() for c in t["constraints"]]})
    return words


def pagila_inputs(tagged=TAGGED) -> DraftInputs:
    source = profile.ProfileSource("postgres", schemas=["pagila"])
    ddl = drafts.ddl_from_folder(REPO / "bench" / "datasets" / "pagila" / "ddl")
    return drafts.gather("Move customers, rentals and payments into pagila_app; payments in integer cents.",
                         source, "pagila_app", ddl, tagged, True)  # top values on: the strip must still hold


def test_no_source_value_reaches_the_drafter_prompt_except_allowed_min_and_max(pagila):  # noqa: F811
    inputs = pagila_inputs()
    [(_, system), (_, user)] = feedback.render_draft_prompt(
        inputs.goal, inputs.source_schema, inputs.target_schema, inputs.profile, False, inputs.tagged, "pagila_app")
    text = system + "\n" + user
    allowed = schema_words(["pagila"]) | candidate_strings({"s": system, "g": inputs.goal})
    leaked = [hit for hit in leaked_values({"prompt": text}, ["pagila"]) if hit[2] not in allowed]
    assert leaked == []
    # min and max: only of columns that are neither tagged nor personal-looking.
    shown = json.loads(user.split('<untrusted_data source="source profile">\n', 1)[1].split("\n</untrusted_data>")[0])
    allowed_values = {str(c.get(k)) for t in shown["tables"] for c in t["columns"] for k in ("min", "max") if k in c}
    for table, col in sorted(TAGGED - {("pagila.film", "rating")}):
        lo, hi = source_q(f"SELECT min({col})::text, max({col})::text FROM {table}")[0]
        for value in (lo, hi):
            value = str(pg_number(value))  # as the profile prints it: 0.00 -> 0, 11.99 -> 11.99
            if value not in allowed_values:  # another column's own min or max is allowed
                assert not re.search(rf"(?<![\d.]){re.escape(value)}(?![\d.])", text), (table, col, value)
    from amigo.personal import looks_personal

    for t in shown["tables"]:
        for c in t["columns"]:
            if (t["name"], c["name"]) in TAGGED or looks_personal(c["name"]):
                assert set(c) <= {"name", "type"}, (t["name"], c)
    assert "top_values" not in user


def pg_number(text: str):
    """A numeric min or max as the profile writes it (amigo/profile/postgres.py); a date stays text."""
    try:
        from decimal import Decimal

        from amigo.profile.postgres import _number

        return _number(Decimal(text))
    except ArithmeticError:
        return text


def reference_expressions(dataset: str) -> set[str]:
    from tests.test_feedback import config_expressions

    cfg = load_config(REPO / "bench" / "reference" / dataset / "config.toml")
    exprs = config_expressions(cfg)
    if cfg.source.kind == "mongodb":  # a document path is a field name the schema shows, not a mapping
        exprs -= {c.source for t in cfg.tables for c in t.columns}
    return exprs


def found(exprs: set[str], text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text)
    return sorted(e for e in exprs if re.search(rf"(?<![\w.]){re.escape(e)}(?![\w])", text))


@pytest.mark.parametrize("dataset", ["demo-planted", "pagila", "chinook", "pagila-mongo"])
def test_no_reference_contract_reaches_a_prompt(dataset, pagila):  # noqa: F811
    """bench/reference/ never reaches a prompt: not the transform agent's (task and schemas), not the
    drafter's (goal, schemas, profile)."""
    exprs = reference_expressions(dataset)
    assert len(exprs) > 10
    task = (REPO / "bench" / "datasets" / dataset / "task.md").read_text()
    assert found(exprs, feedback.render_prefix(task, {}, {})) == []
    assert found(exprs, feedback.DRAFT_SYSTEM) == []
    assert found(exprs, feedback.DRAFT_MONGODB) == []
    if dataset in ("demo-planted", "pagila"):
        schema = {"demo-planted": "legacy", "pagila": "pagila"}[dataset]
        source = profile.ProfileSource("postgres", schemas=[schema])
        cfg = load_config(REPO / "bench" / "reference" / dataset / "config.toml")
        inputs = drafts.gather("Move everything.", source, cfg.live_schema, {}, set(), False)
        for internal in (False, True):
            prompt = feedback.render_draft_prompt(inputs.goal, inputs.source_schema, inputs.target_schema,
                                                  inputs.profile, internal)
            assert found(exprs, "\n".join(t for _, t in prompt)) == [], (dataset, internal)


def test_nothing_in_amigo_reads_bench_reference():
    """Milestone 7 added the bench runner (amigo/bench/), which reads the references to grade runs; this
    test was "no file in amigo/ mentions bench". It now pins where bench may appear: never in the code that
    builds prompts (agent, drafter, feedback, models, checker), and outside amigo/bench/ only in the CLI's
    bench command and the orchestrator's guarded tag drop, whose module reads no file. That no reference
    expression reaches a prompt during a bench run is tested end to end in tests/test_bench.py."""
    mentions = {str(p.relative_to(REPO)) for p in (REPO / "amigo").rglob("*.py") if "bench" in p.read_text()}
    assert {m for m in mentions if not m.startswith("amigo/bench/")} == {"amigo/cli.py", "amigo/orchestrator/runner.py"}
    for package in ("agent", "drafter", "checker", "models"):
        assert not [m for m in mentions if m.startswith(f"amigo/{package}/")], package
    assert "amigo/orchestrator/feedback.py" not in mentions
    imported = (REPO / "amigo" / "bench" / "datasets.py").read_text()  # the module the orchestrator imports
    assert not re.search(r"\bopen\(|read_text|read_bytes|Path\(", imported)
    runner = (REPO / "amigo" / "orchestrator" / "runner.py").read_text()
    assert re.findall(r"from amigo\.bench[\w.]* import \w+", runner) == ["from amigo.bench import datasets"]


def test_a_drafted_config_never_reaches_the_transform_agents_prompt(tmp_path, stub_port, demo_inputs):
    from tests.test_feedback import config_expressions

    ep = endpoint_for(tmp_path, stub_port, "valid")
    result = draft(demo_inputs, Recording(ep), ep)
    exprs = config_expressions(result.config)
    assert len(exprs) > 15
    prefix = feedback.render_prefix(result.task, demo_inputs.source_schema, demo_inputs.target_schema or {})
    assert found(exprs, prefix) == []


# ------------------------------------------------------------------ CLI and API

def test_cli_draft_writes_the_draft_and_audits(tmp_path, stub_port):
    project = tmp_path / "project"
    project.mkdir()
    env = {**os.environ, "AMIGO_PROJECT": str(project), "AMIGO_STATE_DB": str(project / "state.sqlite")}
    args = ["uv", "run", "amigo", "draft", "--goal", GOAL, "--schema", "legacy", "--target-ddl", str(DDL),
            "--models", str(models_file(tmp_path, stub_port, "retry"))]
    r = subprocess.run(args, cwd=REPO, env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert "in 2 attempt(s)" in r.stderr and "open question:" in r.stderr
    config = project / "configs" / "legacy.draft.toml"
    cfg = load_config(config)
    assert [t.name for t in cfg.tables] == ["customers", "orders"] and cfg.target_ddl.schema_file == DDL / "schema.sql"
    text = config.read_text()
    assert text.count("why = ") >= 15 and "open_questions = " in text and "Tagged sensitive by Amigo" in text
    assert (project / "tasks" / "legacy.draft.md").read_text().startswith("Migrate legacy.customers")
    again = subprocess.run(args, cwd=REPO, env=env, capture_output=True, text=True, check=False)
    assert again.returncode == 2 and "--force" in again.stderr
    from amigo.orchestrator.store import Store

    [entry] = [a for a in Store(project / "state.sqlite").audit() if a["action"] == "drafted"]
    assert entry["role"] == "operator" and entry["detail"]["attempts"] == 2 and entry["detail"]["cost_usd"] > 0


@pytest.fixture
def api(tmp_path, stub_port):
    configs = tmp_path / "configs"
    configs.mkdir()
    (configs / "demo.toml").write_text((REPO / "configs" / "demo.toml").read_text().replace('"../seed/', f'"{REPO}/seed/'))
    models = models_file(tmp_path, stub_port, "valid")
    app = create_app(state_db=tmp_path / "state.sqlite", models_path=models, configs_dir=configs,
                     tasks_dir=tmp_path / "tasks", ui_dist=tmp_path / "no-ui")
    for user, roles in (("oscar", ["operator"]), ("vera", ["viewer"])):
        app.state.auth.create_user(user, "correct horse battery", roles)
    headers = {u: {"Authorization": f"Bearer {app.state.auth.create_token(u, 't')}"} for u in ("oscar", "vera")}
    return TestClient(app), headers, app, tmp_path


def test_api_drafts_are_for_operators_and_audited(api):
    client, h, app, tmp = api
    body = {"name": "legacy", "goal": GOAL}
    assert client.post("/api/drafts", json=body, headers=h["vera"]).status_code == 403
    r = client.post("/api/drafts", json=body, headers=h["oscar"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["tables"] == ["customers", "orders"] and out["attempts"] == 1 and out["usage"]["cost_usd"] > 0
    assert (tmp / "configs" / "legacy.draft.toml").is_file() and (tmp / "tasks" / "legacy.draft.md").is_file()
    assert client.post("/api/drafts", json=body, headers=h["oscar"]).status_code == 400  # exists; force to replace
    assert client.post("/api/drafts", json=body | {"name": "Bad Name"}, headers=h["oscar"]).status_code == 400
    [entry] = [a for a in app.state.store.audit() if a["action"] == "drafted"]
    assert entry["user"] == "oscar" and entry["detail"]["name"] == "legacy"


def test_the_mongodb_rules_go_only_to_a_mongodb_draft():
    """A MongoDB contract needs target_key, document paths and expected-only invariants; the drafter is
    told so when the source is MongoDB, and a Postgres draft's system prompt stays as it was."""
    pg = feedback.render_draft_prompt("goal", {"schema": "legacy", "tables": {}}, None, {}, internal=True)
    mongo = feedback.render_draft_prompt("goal", {"schema": "mongodb:pagila", "documents": {}}, None, {},
                                         internal=True)
    assert pg[0] == ("system", feedback.DRAFT_SYSTEM)
    assert mongo[0] == ("system", feedback.DRAFT_SYSTEM + feedback.DRAFT_MONGODB)
    assert "target_key" in mongo[0][1] and "target_key" not in pg[0][1]
    # A rows table's source count is already one per element: a ratio would multiply it again.
    assert 'leave "expected_ratio" out' in feedback.DRAFT_MONGODB
