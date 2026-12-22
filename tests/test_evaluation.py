"""The evaluation suite (amigo eval): the suite file, cost estimate, dry runs with a scripted model, results."""

import json
import subprocess
import sys

import psycopg
import pytest

from amigo import settings
from amigo.evaluation import FORMAT, estimate_cost, load_suite, make_plan, priced, summarize
from amigo.evaluation.runner import run_plan
from amigo.models import ModelError
from amigo.models.fake import FakeModelClient
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.store import Store
from tests.test_orchestrator import BUGS, live_app_fingerprint, submit

REPO = settings.REPO_ROOT
MODELS = str(REPO / "configs" / "models.toml")
SUITE = REPO / "evals" / "demo.toml"


@pytest.fixture(scope="module")
def suite():
    return load_suite(SUITE, REPO)


def target_meta_runs() -> tuple:
    """Every schema in the target, and how many relations it holds: a dry run must change none of it."""
    with psycopg.connect(settings.target_read_dsn()) as conn:
        return tuple(conn.execute(
            "SELECT n.nspname, count(c.oid) FROM pg_namespace n LEFT JOIN pg_class c ON c.relnamespace = n.oid "
            "WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema' GROUP BY 1 ORDER BY 1"))


# ============================================================ the suite file


def test_demo_suite_has_the_write_task_and_a_repair_task_per_planted_bug(suite):
    names = [t.name for t in suite.tasks]
    assert names[0] == "write" and suite.tasks[0].start_from is None
    repairs = [t for t in suite.tasks if t.start_from]
    assert len(repairs) == 7  # one per planted bug in tests/planted_bugs
    bugs = sorted(p.name for p in BUGS.glob("bug*.sql"))
    assert sorted(f.split("/")[-1] for t in repairs for f in t.start_from.values() if "/bug" in f) == bugs
    for t in repairs:  # every table gets a transform, exactly one of them a planted bug
        assert set(t.start_from) == {"customers", "orders"}
        assert sum("/bug" in f for f in t.start_from.values()) == 1


def test_fingerprint_changes_with_any_file_the_suite_uses(suite, tmp_path):
    root = tmp_path / "p"
    for rel in ["evals/demo.toml", "configs/demo_untagged.toml", "tasks/demo.md", *[
            f for t in suite.tasks for f in (t.start_from or {}).values()]]:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes((REPO / rel).read_bytes())
    copy = load_suite(root / "evals/demo.toml", root)
    assert copy.fingerprint() == suite.fingerprint()
    (root / "tasks/demo.md").write_text((root / "tasks/demo.md").read_text() + "\nOne more rule.\n")
    assert load_suite(root / "evals/demo.toml", root).fingerprint() != suite.fingerprint()


def test_a_suite_naming_a_missing_file_or_a_task_twice_is_refused(tmp_path):
    (tmp_path / "s.toml").write_text('[suite]\nname="x"\ndescription="x"\nconfig="nope.toml"\ntask="t.md"\n'
                                     '[[tasks]]\nname="a"\ndescription="a"\n')
    with pytest.raises(ValueError, match="no file"):
        load_suite(tmp_path / "s.toml", tmp_path)
    (tmp_path / "c.toml").write_text("")
    (tmp_path / "t.md").write_text("")
    (tmp_path / "s.toml").write_text('[suite]\nname="x"\ndescription="x"\nconfig="c.toml"\ntask="t.md"\n'
                                     '[[tasks]]\nname="a"\ndescription="a"\n[[tasks]]\nname="a"\ndescription="b"\n')
    with pytest.raises(ValueError, match="unique"):
        load_suite(tmp_path / "s.toml", tmp_path)


def test_plan_defaults_and_refusals(suite):
    plan = make_plan(suite, MODELS, None, None, None, 3)
    assert plan.endpoint.name == "local-ollama" and plan.mode == "fenced" and plan.runs == 8 * 3
    assert make_plan(suite, MODELS, "claude-sonnet-5-5", None, ["write"], 2).mode == "tools"
    with pytest.raises(ValueError, match="no task nope"):
        make_plan(suite, MODELS, None, None, ["nope"], 1)
    with pytest.raises(ValueError, match="no endpoint"):
        make_plan(suite, MODELS, "nope", None, None, 1)
    with pytest.raises(ValueError, match="at least 1"):
        make_plan(suite, MODELS, None, None, None, 0)


def test_cost_estimate_is_zero_for_a_free_endpoint_and_bounded_by_the_run_budget(suite):
    free = make_plan(suite, MODELS, "local-ollama", None, None, 3)
    assert not priced(free.endpoint) and estimate_cost(free, 5.0).expected_usd == 0
    paid = make_plan(suite, MODELS, "claude-sonnet-5-5", None, None, 3)
    cost = estimate_cost(paid, 5.0)
    assert priced(paid.endpoint)
    # 24 runs x 1.5 attempts x (8,000 x $2 + 3,000 x $10) / 1M
    assert cost.expected_usd == pytest.approx(24 * 1.5 * (8_000 * 2 + 3_000 * 10) / 1e6, abs=1e-4)
    assert cost.at_most_usd == 24 * 5.0


def test_summary_leaves_runs_the_endpoint_never_served_out_of_the_pass_rate():
    run = lambda outcome, attempts, cost=0.01: {"outcome": outcome, "attempts": attempts, "cost_usd": cost,
                                                 "tokens": {"input": 10, "output": 5}, "wall_seconds": 1.0}
    s = summarize([run("passed", 1), run("passed", 2), run("failed", 3), run("unavailable", 1, 0)])
    assert (s["runs"], s["counted"], s["passed"], s["pass_rate"]) == (4, 3, 2, pytest.approx(2 / 3, abs=1e-4))
    assert s["first_attempt_passes"] == 1 and s["mean_attempts_when_passed"] == 1.5
    assert s["cost_per_pass_usd"] == pytest.approx(0.015) and s["unavailable"] == 1
    assert summarize([])["pass_rate"] is None


# ============================================================ runs, with a scripted model


def test_a_given_first_attempt_must_cover_every_table(tmp_path):
    orch = Orchestrator(Store(tmp_path / "state.sqlite"), client_factory=lambda ep: FakeModelClient([]))
    with pytest.raises(RunRefused, match="every table"):
        orch.start(RunOptions(config_path="configs/demo_untagged.toml", require_approval=False,  # as amigo eval
                              first_attempt={"customers": "SELECT 1"}))


def test_evaluation_runs_dry_runs_on_staging_and_records_the_results(suite, tmp_path):
    fake = FakeModelClient([
        submit(),  # write 1: passes on the first attempt
        submit("bug3_created_at_as_utc.customers.sql"), submit(),  # write 2: fails once, then passes
        submit(),  # repair-null-emails 1: the given bug fails, the model's first own attempt passes
        ModelError("HTTP 503"), ModelError("HTTP 503"), ModelError("HTTP 503"),  # repair-null-emails 2: never served
    ])
    store = Store(tmp_path / "state.sqlite")
    orch = Orchestrator(store, client_factory=lambda ep: fake)
    plan = make_plan(suite, MODELS, "local-ollama", "tools", ["write", "repair-null-emails"], 2)
    app_before, meta_before = live_app_fingerprint(), target_meta_runs()

    seen = []
    result = run_plan(plan, orch, store, MODELS, started_by="tester", on_run=lambda t, i, r: seen.append((t, i)))

    assert live_app_fingerprint() == app_before and target_meta_runs() == meta_before  # the target is never touched
    assert seen == [("write", 1), ("write", 2), ("repair-null-emails", 1), ("repair-null-emails", 2)]
    assert result["format"] == FORMAT and result["complete"] and result["mode"] == "tools"
    assert result["suite"] == {"name": "demo", "fingerprint": suite.fingerprint(), "max_attempts": 3}
    assert result["endpoint"]["name"] == "local-ollama" and result["endpoint"]["locality"] == "internal"
    write, repair = result["tasks"]
    assert [r["outcome"] for r in write["runs"]] == ["passed", "passed"]
    assert [r["attempts"] for r in write["runs"]] == [1, 2]
    assert "customers.content_hash" in write["runs"][1]["attempt_results"][0]["failed_checks"]
    assert write["summary"]["first_attempt_passes"] == 1 and write["summary"]["mean_attempts_when_passed"] == 1.5
    assert repair["kind"] == "repair"
    assert [r["outcome"] for r in repair["runs"]] == ["passed", "unavailable"]
    assert repair["runs"][0]["attempts"] == 1 and repair["runs"][0]["given_first_attempt"]
    assert repair["summary"]["pass_rate"] == 1.0 and repair["summary"]["unavailable"] == 1
    assert result["summary"]["passed"] == 3 and result["summary"]["counted"] == 3
    assert result["summary"]["tokens"] == {"input": 4 * 4000, "output": 4 * 900}

    for task in result["tasks"]:
        for r in task["runs"]:
            run = store.get_run(r["run_id"])
            assert run["dry_run"] == 1 and run["started_by"] == f"eval:{result['id']}"
    row = store.get_evaluation(result["id"])
    assert row["state"] == "FINISHED" and row["result"] == json.loads(json.dumps(result))
    assert store.list_evaluations()[0]["id"] == result["id"]


def test_a_repair_task_shows_the_model_the_given_sql_and_the_checker_findings_on_it(suite, tmp_path):
    fake = FakeModelClient([submit()])
    store = Store(tmp_path / "state.sqlite")
    orch = Orchestrator(store, client_factory=lambda ep: fake)
    plan = make_plan(suite, MODELS, "local-ollama", "tools", ["repair-rounded-amounts"], 1)
    result = run_plan(plan, orch, store, MODELS, started_by="tester")

    run = store.get_run(result["tasks"][0]["runs"][0]["run_id"])
    assert run["state"] == "SAMPLE_PASSED" and run["attempt"] == 2 and run["max_attempts"] == 4
    given = store.events(run["id"], "attempt_finished")[0]["payload"]
    assert given["given"] and given["model_calls"] == 0
    assert given["transforms"]["orders"] == (BUGS / "bug4_amount_rounded.orders.sql").read_text()
    assert [e["attempt"] for e in store.events(run["id"], "checks_failed")] == [1]
    (request,) = fake.requests  # one model call: its first own attempt
    replies = [m.content for m in request.messages if m.role == "assistant"]
    assert len(replies) == 1 and (BUGS / "bug4_amount_rounded.orders.sql").read_text().strip() in replies[0]
    assert "orders.content_hash" in request.messages[-1].content  # the checker's findings on the given SQL


def test_an_interrupted_evaluation_keeps_what_it_measured(suite, tmp_path):
    def ctrl_c(messages):
        raise KeyboardInterrupt

    fake = FakeModelClient([submit(), ctrl_c])
    store = Store(tmp_path / "state.sqlite")
    orch = Orchestrator(store, client_factory=lambda ep: fake)
    plan = make_plan(suite, MODELS, "local-ollama", "tools", ["write"], 3)
    with pytest.raises(KeyboardInterrupt):
        run_plan(plan, orch, store, MODELS, started_by="tester")
    (row,) = store.list_evaluations()
    assert row["state"] == "INTERRUPTED" and not row["result"]["complete"]
    assert row["result"]["summary"]["passed"] == 1 and row["result"]["finished_at"] is None


# ============================================================ the command


def amigo(*args, stdin=subprocess.DEVNULL) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "amigo.cli", *args], capture_output=True, text=True, check=False,
                          stdin=stdin, cwd=REPO, timeout=60)


def test_eval_list_prints_the_tasks():
    out = amigo("eval", "--list")
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[0].split()[:2] == ["write", "write"]
    assert "repair-chunk-boundary" in out.stdout


def test_a_paid_endpoint_shows_the_cost_and_needs_a_yes(tmp_path):
    out = amigo("eval", "--endpoint", "claude-sonnet-5-5", "--task", "write", "--repeat", "1")
    assert out.returncode == 2
    assert "paid endpoint" in out.stderr and "Expected cost about $0.07" in out.stderr
    assert "at most $5.00" in out.stderr and "pass --yes" in out.stderr


def test_unknown_task_is_a_usage_error():
    out = amigo("eval", "--task", "nope")
    assert out.returncode == 2 and "no task nope" in out.stderr
