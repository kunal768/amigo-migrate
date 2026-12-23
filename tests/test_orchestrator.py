"""The orchestrator end to end, with a scripted fake model and the real engine."""

import json
import re
from pathlib import Path

import psycopg
import pytest

from amigo import settings
from amigo.engine.dev import reset_target
from amigo.models import Completion, ToolCall
from amigo.models.fake import FakeModelClient
from amigo.orchestrator import runner as orch_runner
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.states import TRANSITIONS, InvalidTransition, check_transition
from amigo.orchestrator.store import Store
from tests.approved import approve
from tests.test_feedback import config_expressions, squash

REPO = settings.REPO_ROOT
BUGS = REPO / "tests" / "planted_bugs"


def submit(customers="correct.customers.sql", orders="correct.orders.sql") -> Completion:
    calls = [ToolCall("c1", "submit_transform", json.dumps({"table": "customers", "sql": (BUGS / customers).read_text()})),
             ToolCall("c2", "submit_transform", json.dumps({"table": "orders", "sql": (BUGS / orders).read_text()}))]
    return Completion(text="", tool_calls=calls, finish_reason="tool_calls", input_tokens=4000, output_tokens=900,
                      latency_s=0.7)


def live_app_fingerprint() -> tuple:
    with psycopg.connect(settings.target_read_dsn()) as conn:
        return conn.execute(
            "SELECT 'app'::regnamespace::oid, obj_description('app'::regnamespace), "
            "(SELECT count(*) FROM app.customers), (SELECT count(*) FROM app.orders)").fetchone()


@pytest.fixture
def target(cfg):
    reset_target(cfg)
    yield
    reset_target(cfg)  # leave no 1M-row app_next behind


def orchestrate(tmp_path, script, **opts):
    """The fake model answers with tool calls, so these runs use tools mode explicitly
    (the local endpoint's default is fenced SQL; see configs/models.toml)."""
    fake = FakeModelClient(script)
    store = Store(tmp_path / "state.sqlite")
    approve(store, opts.get("config_path", "configs/demo.toml"), opts.get("task_path", "tasks/demo.md"))
    orch = Orchestrator(store, client_factory=lambda ep: fake)
    run_id = orch.start(RunOptions(**{"use_tools": True, **opts}))
    return orch, store, fake, run_id


def states(store, run_id) -> list[str]:
    return [e["payload"]["to"] for e in store.events(run_id, "state")]


def sent_text(fake) -> list[str]:
    """Everything Amigo itself sent (not the model's own replies)."""
    return [m.content for r in fake.requests for m in r.messages if m.role != "assistant"]


# ============================================================ the happy path with one retry


def test_failed_sample_feeds_back_and_the_retry_reaches_awaiting_approval(tmp_path, target, cfg):
    before = live_app_fingerprint()
    orch, store, fake, run_id = orchestrate(tmp_path, [submit("bug1_null_email_dropped.customers.sql"), submit()])
    run = orch.run(run_id)

    assert run["state"] == "AWAITING_APPROVAL", run
    assert run["attempt"] == 2 and run["policy"] == "masked" and run["endpoint"] == "local-ollama"
    assert run["locality"] == "internal"
    assert states(store, run_id) == ["PLANNING", "SAMPLE_RUN", "SAMPLE_CHECK", "PLANNING", "SAMPLE_RUN",
                                     "SAMPLE_CHECK", "LOADING", "FINAL_CHECK", "AWAITING_APPROVAL"]
    failed = store.events(run_id, "checks_failed")[0]["payload"]["checks"]
    assert "customers.row_count" in failed
    final = store.events(run_id, "final_check")[0]["payload"]
    assert final["passed"] and final["checks_passed"] == final["checks_total"]
    assert live_app_fingerprint() == before, "the live app schema must not change before approval"

    attempts = store.events(run_id, "attempt_finished")
    assert [a["payload"]["ok"] for a in attempts] == [True, True]
    assert all(a["payload"]["input_tokens"] == 4000 and "cost_usd" in a["payload"] for a in attempts)
    assert all("latency_s" in e["payload"] for e in store.events(run_id, "model_call"))
    assert run["tokens"] == 2 * (4000 + 900)

    # The second prompt carries compacted, masked feedback; nothing from configs/ or tagged columns.
    feedback_msg = fake.requests[1].messages[-1].content
    assert "customers.row_count" in feedback_msg and "<untrusted_data" in feedback_msg
    exprs = config_expressions(cfg)
    for text in sent_text(fake):
        leaked = [e for e in exprs if re.search(rf"(?<![\w.]){re.escape(e)}(?![\w])", squash(text))]
        assert not leaked, leaked
    assert not re.search(r"\+1-555-\d{4}", " ".join(sent_text(fake))), "raw phone numbers reached the model"
    # Stable prefix across attempts.
    assert fake.requests[0].messages[:2] == fake.requests[1].messages[:2]


# ============================================================ failure paths


def test_three_failed_attempts_end_in_failed_without_a_fourth_call(tmp_path, target):
    bug = "bug7_chunk_boundary_off_by_one.orders.sql"
    orch, store, fake, run_id = orchestrate(tmp_path, [submit(orders=bug)] * 3)
    run = orch.run(run_id)
    assert run["state"] == "FAILED" and run["failure_reason"] == "attempts_exhausted"
    assert len(fake.requests) == 3 and fake.script == []
    assert "LOADING" not in states(store, run_id)
    assert len(store.events(run_id, "checks_failed")) == 3


def test_an_unusable_answer_counts_as_an_attempt(tmp_path, target):
    bad = Completion(text="", tool_calls=[ToolCall("x", "read_schema", "{bad json")] * 3, finish_reason="tool_calls")
    orch, store, _fake, run_id = orchestrate(tmp_path, [bad, submit()], max_attempts=2)
    run = orch.run(run_id)
    first = store.events(run_id, "attempt_finished")[0]["payload"]
    assert first["failure"] == "malformed" and first["malformed_calls"] == 3
    assert run["state"] == "AWAITING_APPROVAL" and run["attempt"] == 2


def test_budget_exhaustion_fails_cleanly_before_any_engine_work(tmp_path, target):
    models = tmp_path / "models.toml"
    models.write_text((REPO / "configs" / "models.toml").read_text().replace("max_tokens = 400000", "max_tokens = 500"))
    orch, store, fake, run_id = orchestrate(tmp_path, [submit()], models_path=str(models))
    run = orch.run(run_id)
    assert run["state"] == "FAILED" and run["failure_reason"] == "budget_tokens"
    assert fake.requests == [] and states(store, run_id) == ["PLANNING", "FAILED"]
    assert store.events(run_id, "state")[-1]["payload"]["reason"] == "budget_tokens"


def test_sensitive_tables_refuse_an_external_endpoint(tmp_path):
    models = tmp_path / "models.toml"
    models.write_text((REPO / "configs" / "models.toml").read_text().replace(
        'locality = "internal"', 'locality = "external"'))
    store = Store(tmp_path / "state.sqlite")
    approve(store)
    with pytest.raises(RunRefused, match="internal endpoints"):
        Orchestrator(store, client_factory=lambda ep: FakeModelClient([])).start(RunOptions(models_path=str(models)))
    with sqlite_rows(tmp_path / "state.sqlite") as rows:
        assert rows == []  # nothing was started


class sqlite_rows:
    def __init__(self, path: Path):
        import sqlite3
        self.conn = sqlite3.connect(path)

    def __enter__(self):
        return self.conn.execute("SELECT id FROM runs").fetchall()

    def __exit__(self, *exc):
        self.conn.close()


def test_resume_continues_from_the_interrupted_state(tmp_path, target, monkeypatch):
    orch, store, fake, run_id = orchestrate(tmp_path, [submit()])
    real_finalize = orch_runner.engine.finalize

    def crash(*a, **k):
        raise RuntimeError("process died during FINAL_CHECK")

    monkeypatch.setattr(orch_runner.engine, "finalize", crash)
    with pytest.raises(RuntimeError):
        orch.run(run_id)
    assert store.get_run(run_id)["state"] == "FINAL_CHECK"

    monkeypatch.setattr(orch_runner.engine, "finalize", real_finalize)
    run = Orchestrator(store, client_factory=lambda ep: FakeModelClient([])).run(run_id)
    assert run["state"] == "AWAITING_APPROVAL" and len(fake.requests) == 1  # no new model calls


# ============================================================ the state machine


def test_invalid_transitions_are_rejected():
    every = set(TRANSITIONS)
    for current, allowed in TRANSITIONS.items():
        for new in every - allowed:
            with pytest.raises(InvalidTransition):
                check_transition(current, new)
    with pytest.raises(InvalidTransition):
        check_transition("PLANNING", "AWAITING_APPROVAL")  # can't skip the checks
    with pytest.raises(InvalidTransition):
        check_transition("SAMPLE_CHECK", "CUTOVER")  # can't skip approval


# ============================================================ tagged vs untagged configs


def external_models(tmp_path) -> str:
    models = tmp_path / "models.toml"
    models.write_text((REPO / "configs" / "models.toml").read_text().replace(
        'locality = "internal"', 'locality = "external"'))
    return str(models)


def test_the_default_demo_config_refuses_external_endpoints(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    approve(store)
    with pytest.raises(RunRefused, match="customers"):
        Orchestrator(store, client_factory=lambda ep: FakeModelClient([])).start(
            RunOptions(config_path="configs/demo.toml", models_path=external_models(tmp_path)))


def test_the_untagged_synthetic_config_may_use_external_endpoints(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    approve(store, "configs/demo_untagged.toml")
    run_id = Orchestrator(store, client_factory=lambda ep: FakeModelClient([])).start(
        RunOptions(config_path="configs/demo_untagged.toml", models_path=external_models(tmp_path)))
    assert store.get_run(run_id)["locality"] == "external"


def test_untagged_config_differs_from_demo_only_in_tags():
    from amigo.checker.config import load_config

    tagged, untagged = load_config(REPO / "configs" / "demo.toml"), load_config(REPO / "configs" / "demo_untagged.toml")
    same = {"name": True, "tables": {"__all__": {"columns": {"__all__": {"sensitive"}}}}}
    assert untagged.model_dump(exclude=same) == tagged.model_dump(exclude=same)
    assert "untagged" in untagged.name and "synthetic" in untagged.name  # never mistaken for the tagged config
    assert not any(c.sensitive for t in untagged.tables for c in t.columns)
    assert "SYNTHETIC DATA ONLY" in (REPO / "configs" / "demo_untagged.toml").read_text().splitlines()[1]


def test_fenced_mode_end_to_end_reaches_the_sample_run(tmp_path, target):
    """The local endpoint's default mode: SQL in fenced blocks, no tools sent."""
    sql = {t: (BUGS / f"correct.{t}.sql").read_text() for t in ("customers", "orders")}
    text = "\n".join(f"```sql\n-- table: {t}\n{s}\n```" for t, s in sql.items())
    bug = (BUGS / "bug7_chunk_boundary_off_by_one.orders.sql").read_text()
    wrong = f"```sql\n-- table: customers\n{sql['customers']}\n```\n```sql\n-- table: orders\n{bug}\n```"
    orch, _store, fake, run_id = orchestrate(tmp_path, [Completion(text=wrong), Completion(text=text)],
                                            use_tools=False, max_attempts=2)
    run = orch.run(run_id)
    assert run["state"] == "AWAITING_APPROVAL" and run["use_tools"] == 0
    assert all(r.tools is None for r in fake.requests)
    assert "orders.row_count" in fake.requests[1].messages[-1].content


# ============================================================ actionable failure reasons


def text_reply(text: str) -> Completion:
    return Completion(text=text, finish_reason="stop")


AS_TEXT = '{"name": "submit_transform", "arguments": {"table": "customers", "sql": "..."}}'


def test_tool_calls_written_as_text_give_an_actionable_reason(tmp_path, target):
    orch, store, _fake, run_id = orchestrate(tmp_path, [text_reply(AS_TEXT)] * 3, max_attempts=1)
    run = orch.run(run_id)
    assert run["state"] == "FAILED" and run["failure_reason"] == "tool_calls_as_text"
    assert "supports_tools = false" in run["failure_detail"] and "local-ollama" in run["failure_detail"]
    assert {e["payload"]["kind"] for e in store.events(run_id, "malformed_call")} == {"tool_call_as_text"}


def test_mixed_malformed_calls_keep_the_generic_reason(tmp_path, target):
    bad_json = Completion(text="", tool_calls=[ToolCall("x", "read_schema", "{bad")], finish_reason="tool_calls")
    orch, _store, _fake, run_id = orchestrate(tmp_path, [text_reply(AS_TEXT), bad_json, text_reply("I think...")],
                                              max_attempts=1)
    run = orch.run(run_id)
    assert run["failure_reason"] == "attempts_exhausted"


def test_engine_runs_are_recorded_when_they_start_not_when_they_finish(tmp_path, target, monkeypatch):
    """The UI shows a sample or a load live only if the run already knows that engine
    run's id when its first chunk updates arrive."""
    at_first_update: dict[str, tuple[str, dict]] = {}
    real_load = orch_runner.engine.load

    def spying_load(cfg, transforms, db, mode, workers, on_event):
        def check(event):
            if event.get("type") == "chunks" and mode not in at_first_update:
                at_first_update[mode] = (event["run_id"], store.get_run(run_id))
            on_event(event)
        return real_load(cfg, transforms, db=db, mode=mode, workers=workers, on_event=check)

    monkeypatch.setattr(orch_runner.engine, "load", spying_load)
    orch, store, _fake, run_id = orchestrate(tmp_path, [submit()])
    assert orch.run(run_id)["state"] == "AWAITING_APPROVAL"
    sample_run, during_sample = at_first_update["sample"]
    assert sample_run in during_sample["sample_run_ids"]
    full_run, during_load = at_first_update["full"]
    assert during_load["load_run_id"] == full_run


# ============================================================ SQL errors in feedback (demo-v2 feedback gap)


def submit_sql(orders_sql: str) -> Completion:
    calls = [ToolCall("c1", "submit_transform", json.dumps({"table": "customers",
                                                            "sql": (BUGS / "correct.customers.sql").read_text()})),
             ToolCall("c2", "submit_transform", json.dumps({"table": "orders", "sql": orders_sql}))]
    return Completion(text="", tool_calls=calls, finish_reason="tool_calls", input_tokens=4000, output_tokens=900)


def test_sql_error_feedback_names_the_line_and_never_carries_a_failing_row(tmp_path, cfg):
    """Through the real engine (dry run, staging): Postgres's position becomes a line of the model's
    own SQL; a NOT NULL violation's DETAIL ("Failing row contains (...)") never reaches the prompt."""
    correct = (BUGS / "correct.orders.sql").read_text()
    lines = correct.splitlines()
    assert lines[21].strip().startswith("placed_at AT TIME ZONE")
    unknown_column = "\n".join(lines[:21] + ["    placed_at AT TIME ZONE 'America/New_York' + no_such_col"]
                               + lines[22:])
    null_amount = correct.replace("round(trim(amount)::numeric * 100)::bigint", "NULL::bigint")
    orch, _store, fake, run_id = orchestrate(tmp_path, [submit_sql(unknown_column), submit_sql(null_amount),
                                                       submit()], dry_run=True)
    run = orch.run(run_id)
    assert run["state"] == "SAMPLE_PASSED" and len(fake.requests) == 3

    after_unknown = fake.requests[1].messages[-1].content
    assert 'column "no_such_col" does not exist' in after_unknown
    assert ("At line 22 of your transform: placed_at AT TIME ZONE 'America/New_York' + no_such_col"
            in after_unknown)
    after_null = fake.requests[2].messages[-1].content
    assert 'null value in column "amount_cents"' in after_null
    assert "Failing row" not in after_null and "DETAIL" not in after_null
    assert not any("Failing row" in t for t in sent_text(fake))


def test_a_run_masks_errors_with_its_own_catalog(tmp_path):
    orch, _store, _fake, run_id = orchestrate(tmp_path, [], dry_run=True)
    ex = orch._context(run_id).exposure
    assert {"amigo_landing.customers", "app_next.orders.status", "legacy.orders"} <= ex.identifiers
    assert ex.sql_error('relation "amigo_landing.customers" does not exist') == \
        'relation "amigo_landing.customers" does not exist'
    assert "john.smith" not in ex.sql_error('invalid input syntax for type bigint: "john.smith"')
    assert '"jose"' not in ex.sql_error('invalid input syntax for type bigint: "jose"')
    assert "orders_amount_cents_check" in ex.identifiers  # constraint names come from the target's catalog


# ============================================================ resume rebuilds the conversation (#9)


def test_a_run_that_dies_while_planning_resumes_with_its_earlier_attempts(tmp_path, target):
    """Attempt 1 fails the sample check; the process dies during attempt 2. On resume, the model's
    first prompt carries attempt 1's SQL and its failed checks, as a live run's summary would."""
    orch, store, fake, run_id = orchestrate(tmp_path, [submit("bug1_null_email_dropped.customers.sql"),
                                                       RuntimeError("process died while planning")])
    with pytest.raises(RuntimeError):
        orch.run(run_id)
    assert store.get_run(run_id)["state"] == "PLANNING"

    resumed = FakeModelClient([submit()])
    run = Orchestrator(store, client_factory=lambda ep: resumed).run(run_id)
    assert run["state"] == "AWAITING_APPROVAL" and run["attempt"] == 3
    first = [m.content for m in resumed.requests[0].messages if m.role == "user"]
    summary = next(t for t in first if t.startswith("Summary of attempt 1:"))
    failed = next(e["payload"]["checks"] for e in store.events(run_id, "checks_failed") if e["attempt"] == 1)
    assert all(check in summary for check in failed) and "customers.row_count" in failed
    bug1 = (BUGS / "bug1_null_email_dropped.customers.sql").read_text().strip()
    assert bug1 in summary
    restored = store.events(run_id, "history_restored")
    assert [a["attempt"] for a in restored[0]["payload"]["attempts"]] == [1]
    # The prefix (system prompt, task and schemas) is the same as before the restart.
    assert [m.content for m in resumed.requests[0].messages[:2]] == [m.content for m in fake.requests[0].messages[:2]]


def test_a_fresh_run_restores_nothing(tmp_path, target):
    orch, store, _fake, run_id = orchestrate(tmp_path, [submit()])
    orch.run(run_id)
    assert store.events(run_id, "history_restored") == []
