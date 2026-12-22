"""Python transforms (issue #4): the contract, the agent's submissions, the engine path, and the sandbox.

Most engine tests here run the sandbox's own program with the local Python instead of Docker, to test
the streaming protocol and the load without a Docker daemon. The escape tests at the end need Docker
and are skipped without it; CI runs them."""

import json
import shutil
import subprocess
import sys

import psycopg
import pytest

from amigo import settings
from amigo.agent.loop import SYSTEM_FENCED, SYSTEM_TOOLS, parse_fenced
from amigo.agent.tools import Rejected, parse_call, tool_specs
from amigo.checker.config import Config, load_config
from amigo.engine import sandbox
from amigo.engine.runner import EngineError, load
from amigo.engine.transform import MARKER, check_code, is_python
from amigo.models import ToolCall

REPO = settings.REPO_ROOT
PY = REPO / "tests" / "python_transforms"
BUGS = REPO / "tests" / "planted_bugs"
TABLES = ["customers", "orders"]


def config(python_for=("customers",)) -> Config:
    cfg = load_config(REPO / "configs" / "demo_untagged.toml")
    tables = [t.model_copy(update={"transform_languages": ["sql", "python"]}) if t.name in python_for else t
              for t in cfg.tables]
    return cfg.model_copy(update={"tables": tables})


def transforms(customers="correct.customers.py", orders="correct.orders.sql") -> dict[str, str]:
    pick = lambda f: (PY / f if f.endswith(".py") else BUGS / f).read_text()
    return {"customers": pick(customers), "orders": pick(orders)}


@pytest.fixture
def local_sandbox(monkeypatch):
    """The sandbox's runner on the local Python, not in Docker: the protocol and the load, no isolation."""
    monkeypatch.setattr(sandbox, "docker_command", lambda name, limits: [sys.executable, "-I", "-S", "-c", sandbox.RUNNER])


def staging(sql: str):
    with psycopg.connect(settings.staging_dsn()) as conn:
        return conn.execute(sql).fetchall()


# ============================================================ the contract


def test_check_code_accepts_a_transform_function_and_explains_what_is_wrong():
    good = (PY / "correct.customers.py").read_text()
    assert is_python(good) and not is_python("INSERT INTO x SELECT 1")
    check_code(good)
    for code, reason in [
        ("def transform(rows):\n    return rows", "must start with the line"),
        (f"{MARKER}\ndef transform(rows:\n", "syntax error at line"),
        (f"{MARKER}\ndef convert(rows):\n    return rows", r"top-level function `transform\(rows\)`"),
        (f"{MARKER}\ndef transform(a, b):\n    return a", "exactly one argument"),
        (f"{MARKER}\n" + "x = 1\n" * 20_000 + "def transform(rows):\n    return rows", "longer than"),
    ]:
        with pytest.raises(ValueError, match=reason):
            check_code(code)


def test_error_messages_keep_column_names_and_hide_quoted_values():
    names = frozenset({"full_name", "email"})
    assert sandbox.safe_message("KeyError: 'email'", names) == "KeyError: 'email'"
    msg = sandbox.safe_message("invalid literal for int() with base 10: 'ana@example.test'\nmore", names)
    assert msg == "invalid literal for int() with base 10: <value>"
    assert "secret" not in sandbox.safe_message('bad value "secret" here', names)


def test_the_docker_command_locks_the_container_down():
    cmd = sandbox.docker_command("x", sandbox.Limits(image="python:3.12-slim", timeout_s=5))
    joined = " ".join(cmd)
    for flag in ("--network none", "--read-only", "--user 65534:65534", "--cap-drop ALL",
                 "--security-opt no-new-privileges", "--memory 256m", "--pids-limit 64", "--rm"):
        assert flag in joined, flag
    assert "-v" not in cmd and "--volume" not in cmd and "--mount" not in cmd  # nothing of the host
    assert not any(a.startswith("--env-file") for a in cmd)
    assert [a for a in cmd if a == "--env"] == ["--env"]  # only PYTHONDONTWRITEBYTECODE


# ============================================================ the agent


def test_python_is_offered_only_for_tables_that_allow_it():
    assert "language" not in tool_specs(TABLES)[1].parameters["properties"]
    spec = tool_specs(TABLES, ["customers"])[1]
    assert spec.parameters["properties"]["language"]["enum"] == ["sql", "python"]
    assert "For customers you may set language to python" in spec.description

    code = (PY / "correct.customers.py").read_text().replace(MARKER + "\n", "")  # the marker is added for the model
    call = ToolCall("1", "submit_transform", json.dumps({"table": "customers", "language": "python", "sql": code}))
    assert parse_call(call, TABLES, ["customers"]).text().startswith(MARKER)
    with pytest.raises(Rejected, match="aren't allowed for orders"):
        parse_call(ToolCall("2", "submit_transform", json.dumps({"table": "orders", "language": "python", "sql": code})),
                   TABLES, ["customers"])
    with pytest.raises(Rejected, match="aren't allowed for customers"):
        parse_call(call, TABLES, [])


def test_fenced_answers_may_mix_a_python_block_and_a_sql_block():
    code = (PY / "correct.customers.py").read_text().replace(MARKER + "\n", "")
    sql = (BUGS / "correct.orders.sql").read_text()
    text = f"```python\n# table: customers\n{code}\n```\n\n```sql\n-- table: orders\n{sql}\n```"
    found = parse_fenced(text, TABLES, ["customers"])
    assert is_python(found["customers"]) and not is_python(found["orders"])
    with pytest.raises(Rejected):
        parse_fenced(text, TABLES, [])


def test_the_prompt_prefix_mentions_python_only_when_a_table_allows_it():
    from amigo.agent.loop import Agent
    from amigo.models import load_endpoints
    from amigo.models.fake import FakeModelClient

    endpoint = load_endpoints(REPO / "configs" / "models.toml").endpoints["local-ollama"]

    def agent(python_tables, use_tools):
        a = Agent(FakeModelClient([]), endpoint,
                  TABLES, read_schema=lambda s: "", summarize=lambda *a: "", budget=None, on_event=lambda *a: None,
                  use_tools=use_tools, python_tables=python_tables)
        a.start("task")
        return a.prefix[0].content

    assert agent([], True) == SYSTEM_TOOLS and agent([], False) == SYSTEM_FENCED  # unchanged for SQL-only runs
    assert "Python transform" in agent(["customers"], True) and "```python" in agent(["customers"], False)


# ============================================================ the engine (local runner)


def test_a_python_transform_loads_and_passes_the_same_checks_as_sql(local_sandbox):
    summary = load(config(), transforms(), db="staging", mode="sample", workers=2)
    assert summary.status == "verified", summary.problems
    assert staging("SELECT count(*) FROM amigo_landing.customers")[0][0] == 0  # streamed, never landed
    (n,) = staging("SELECT count(*) FROM app_next.customers")[0]
    assert n > 0


def test_a_python_bug_is_caught_like_a_sql_bug(local_sandbox):
    summary = load(config(), transforms(customers="truncated.customers.py"), db="staging", workers=2)
    assert summary.status == "failed"
    assert {c for p in summary.problems for c in p.failed_checks} >= {"customers.content_hash"}
    assert not [p for p in summary.problems if p.status == "error"]


def test_rejected_rows_go_to_quarantine_and_the_checker_judges_them(local_sandbox):
    cfg = config(python_for=("customers", "orders"))
    summary = load(cfg, transforms(orders="rejects.orders.py"), db="staging", mode="sample", workers=1)
    assert summary.status == "failed"
    assert "orders.quarantine" in {c for p in summary.problems for c in p.failed_checks}
    # The checker saw the rows the transform set aside: keys divisible by 997 that aren't orphans.
    (failure,) = [r[0] for r in staging(f"SELECT failure FROM amigo_meta.chunks WHERE run_id = '{summary.run_id}' "
                                        "AND failure ? 'orders.quarantine'")]
    wrong = failure["orders.quarantine"]["wrongly_quarantined"]
    assert wrong and all(k % 997 == 0 for k in wrong)


@pytest.mark.parametrize(("body", "expected"), [
    ('    for r in rows:\n        int(r["email"] or "x")\n        yield {}',
     "python: ValueError at line 4: invalid literal for int() with base 10: <value>"),
    ('    for r in rows:\n        yield {"nope": 1}', "doesn't have"),
    ('    for r in rows:\n        print(r)\n        yield {}', "isn't a row"),
    ('    yield 42', "transform yielded a int"),
])
def test_a_failing_python_transform_is_a_chunk_error_with_no_values(local_sandbox, body, expected):
    code = f"{MARKER}\ndef transform(rows):\n{body}\n"
    summary = load(config(), {**transforms(), "customers": code}, db="staging", workers=1)
    assert summary.status == "failed"
    (problem,) = summary.problems
    assert problem.status == "error" and expected in problem.error
    assert "@" not in problem.error  # no email address, or any other value, in the ledger's error


def test_the_engine_refuses_python_for_a_table_that_does_not_allow_it():
    with pytest.raises(EngineError, match="Python transforms aren't allowed"):
        load(config(python_for=()), transforms(), db="staging")
    with pytest.raises(EngineError, match="top-level function"):
        load(config(), {**transforms(), "customers": f"{MARKER}\nx = 1\n"}, db="staging")


# ============================================================ the sandbox itself (Docker)


def docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


needs_docker = pytest.mark.skipif(not docker_ready(), reason="needs a Docker daemon (CI has one)")


def sandboxed(body: str, timeout_s: float = 20, **limits):
    """Run a Python transform over customers ids 1..50 in the real Docker sandbox."""
    code = f"{MARKER}\nimport os, socket, subprocess, sys, time\ndef transform(rows):\n{body}\n"
    lim = sandbox.Limits(timeout_s=timeout_s, **limits)
    from amigo.connectors.postgres import PostgresSource

    table = load_config(REPO / "configs" / "demo.toml").tables[0]
    with psycopg.connect(settings.source_dsn(), autocommit=True) as src, \
            psycopg.connect(settings.staging_dsn()) as dst:
        dst.execute("CREATE SCHEMA IF NOT EXISTS amigo_sandbox_test")
        dst.execute("CREATE TABLE amigo_sandbox_test.out (id bigint, first_name text)")
        try:
            return sandbox.run_chunk(dst, code=code, rows=PostgresSource(src).iter_rows(table, 1, 51),
                                     schema="amigo_sandbox_test", table="out",
                                     quarantine_table="amigo_meta.rejected_rows", run_id="t", limits=lim)
        finally:
            dst.rollback()  # the schema and table were made in this transaction: nothing stays


@needs_docker
def test_docker_sandbox_runs_a_transform():
    assert sandboxed('    for r in rows:\n        yield {"id": r["id"], "first_name": "x"}').loaded > 0


@needs_docker
@pytest.mark.parametrize(("body", "reason"), [
    ('    socket.create_connection(("1.1.1.1", 53), timeout=3)\n    yield {}', "Error"),  # no network
    ('    open("/escape.txt", "w").write("x")\n    yield {}', "Error"),  # read-only, and not root
    (('    open("/tmp/x.py", "w").write("x")\n    os.chmod("/tmp/x.py", 0o755)\n'
      '    subprocess.run(["/tmp/x.py"], check=True)\n    yield {}'), "Error"),  # /tmp is noexec
    ('    raise RuntimeError(f"{os.getuid()} {[k for k in os.environ if \'DSN\' in k or \'AMIGO\' in k]}")\n    yield {}',
     r"RuntimeError at line 4: 65534 \[\]"),  # not root, and none of Amigo's settings
])
def test_docker_sandbox_stops_escapes(body, reason):
    with pytest.raises(sandbox.SandboxError, match=reason):
        sandboxed(body)


@needs_docker
def test_docker_sandbox_stops_a_long_run():
    with pytest.raises(sandbox.SandboxError, match="longer than 3 seconds"):
        sandboxed("    while True:\n        pass\n    yield {}", timeout_s=3)


@needs_docker
def test_docker_sandbox_stops_a_memory_hog():
    with pytest.raises(sandbox.SandboxError, match="memory|MemoryError"):
        sandboxed("    x = []\n    while True:\n        x.append(bytearray(10_000_000))\n    yield {}")


@needs_docker
def test_docker_sandbox_stops_a_fork_bomb():
    with pytest.raises(sandbox.SandboxError):
        sandboxed("    while True:\n        os.fork()\n    yield {}", timeout_s=10)
