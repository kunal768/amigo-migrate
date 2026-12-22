"""The agent loop against a scripted fake model: tool validation, malformed
calls, fenced fallback, refusals, timeouts, budgets, events and the prompt prefix."""

import json

import pytest

from amigo.agent.budget import Budget
from amigo.agent.loop import Agent, parse_fenced
from amigo.agent.tools import Malformed, Rejected, parse_call
from amigo.models import Completion, ModelRefused, ModelTimeout, ToolCall
from amigo.models.endpoints import Endpoint
from amigo.models.fake import FakeModelClient

TABLES = ["customers", "orders"]
SQL = {t: f"INSERT INTO app_next.{t} SELECT * FROM amigo_landing.{t} WHERE id >= :lo AND id < :hi" for t in TABLES}


def call(name: str, args, id_: str = "c") -> ToolCall:
    return ToolCall(id_, name, args if isinstance(args, str) else json.dumps(args))


def reply(*calls: ToolCall, text: str = "", tokens=(1000, 200), cached=None, latency=0.5) -> Completion:
    return Completion(text=text, tool_calls=list(calls), input_tokens=tokens[0], output_tokens=tokens[1],
                      cached_tokens=cached, latency_s=latency, finish_reason="tool_calls" if calls else "stop")


def submit_all() -> Completion:
    return reply(*(call("submit_transform", {"table": t, "sql": SQL[t]}, f"s{i}") for i, t in enumerate(TABLES)))


def make(script, use_tools=True, clock=None, budget=None, **endpoint_kw):
    ep = Endpoint(name="ep", base_url="http://x/v1", model="m", locality="internal",
                  context_window=endpoint_kw.pop("context_window", 32000), **endpoint_kw)
    fake = FakeModelClient(script)
    events: list[tuple[str, dict]] = []
    b = Budget(**({"max_tokens": 1_000_000, "max_cost_usd": 100.0, "max_wall_seconds": 3600,
                   "context_limit_tokens": int(ep.context_window * 0.9) - ep.max_output_tokens,
                   "max_output_tokens": ep.max_output_tokens} | (budget or {})),
               **({"clock": clock} if clock else {}))
    agent = Agent(fake, ep, TABLES, read_schema=lambda side: f"<schema {side}>",
                  summarize=lambda n, tr, failed: f"Summary of attempt {n}: failed {failed}",
                  budget=b, on_event=lambda t, p: events.append((t, p)), use_tools=use_tools)
    agent.start("PREFIX: task + schemas")
    return agent, fake, events


# ============================================================ tool-call validation


@pytest.mark.parametrize("args", [{"side": "../configs/demo.toml"}, {"side": "configs"}, {"side": "source", "path": "x"},
                                  {}, {"side": 1}])
def test_read_schema_accepts_only_source_or_target(args):
    with pytest.raises(Malformed):
        parse_call(call("read_schema", args), TABLES)


@pytest.mark.parametrize("bad", [
    call("read_file", {"path": "configs/demo.toml"}),
    call("read_schema", "{not json"),
    call("read_schema", "[1, 2]"),
    call("submit_transform", {"table": "customers"}),
    call("submit_transform", {"table": "secrets", "sql": SQL["customers"]}),
    call("submit_transform", {"table": "customers", "sql": SQL["customers"], "extra": 1}),
])
def test_malformed_calls_are_rejected(bad):
    with pytest.raises(Malformed):
        parse_call(bad, TABLES)


def test_transform_without_chunk_bounds_is_rejected_but_not_malformed():
    with pytest.raises(Rejected, match=":lo"):
        parse_call(call("submit_transform", {"table": "customers", "sql": "INSERT INTO app_next.customers SELECT 1"}),
                   TABLES)


def test_the_tools_cannot_reach_configs():
    """Behavioral: whatever the model asks for, read_schema returns a schema or an error, never a file."""
    agent, _, _ = make([reply(call("read_schema", {"side": "../../configs/demo.toml"}, "a"),
                              call("read_schema", {"side": "source"}, "b")), submit_all()])
    agent.attempt(1, "go")
    tool_results = [m.content for m in agent.messages() if m.role == "tool"]
    assert tool_results[0].startswith("Error: malformed call")
    assert tool_results[1] == "<schema source>"
    assert not any("[[tables" in r or "orphan_condition" in r for r in tool_results)


@pytest.mark.parametrize("bad", [
    call("read_schema", {"side": "../configs/shop.draft.toml"}),
    call("read_schema", {"side": "../../tasks/shop.draft.md"}),
    call("read_schema", {"side": "tasks"}),
    call("submit_transform", {"table": "../configs/demo.toml", "sql": SQL["customers"]}),
    call("submit_transform", {"table": "configs/shop.draft.toml", "sql": SQL["customers"]}),
    call("read_file", {"path": "tasks/shop.draft.md"}),
    call("write_file", {"path": "configs/demo.toml", "text": "x"}),
])
def test_no_tool_path_reads_or_writes_a_config_or_a_draft(bad):
    """Every tool takes a side (source or target) or one of the run's tables, never a path: a config, a draft
    config or a draft task can be neither read nor written through a tool call."""
    with pytest.raises(Malformed):
        parse_call(bad, TABLES)


# ============================================================ malformed calls per attempt


def test_three_malformed_calls_fail_the_attempt_by_default():
    agent, fake, events = make([reply(call("read_schema", "{bad")) for _ in range(3)])
    result = agent.attempt(1, "go")
    assert result.failure == "malformed" and result.malformed == 3 and len(fake.requests) == 3
    assert sum(1 for t, _ in events if t == "malformed_call") == 3
    errors = [m.content for m in agent.messages() if m.role == "tool"]
    assert all(e.startswith("Error: malformed call") for e in errors)


def test_malformed_limit_is_a_per_endpoint_setting():
    agent, fake, _ = make([reply(call("read_schema", "{bad"))], max_malformed_calls_per_attempt=1)
    assert agent.attempt(1, "go").failure == "malformed" and len(fake.requests) == 1


def test_tool_calls_written_as_plain_text_count_as_malformed():
    text = 'submit_transform({"table": "customers", "sql": "..."})'
    agent, _, _ = make([reply(text=text), submit_all()])
    result = agent.attempt(1, "go")
    assert result.failure is None and result.malformed == 1
    assert any("Do not write tool calls as plain text" in m.content for m in agent.messages() if m.role == "user")


def test_rejected_submission_gets_an_error_and_can_be_fixed():
    bad = call("submit_transform", {"table": "customers", "sql": "INSERT INTO app_next.customers SELECT 1"}, "x")
    agent, _, _ = make([reply(bad), submit_all()])
    result = agent.attempt(1, "go")
    assert result.transforms == SQL and result.malformed == 0


# ============================================================ fenced fallback


FENCED_OK = "Here you go.\n```sql\n-- table: customers\n" + SQL["customers"] + "\n```\n```sql\n-- table: orders\n" + \
            SQL["orders"] + "\n```"


def test_fenced_mode_parses_one_block_per_table():
    agent, fake, _ = make([reply(text=FENCED_OK)], use_tools=False)
    result = agent.attempt(1, "go")
    assert result.transforms == SQL
    assert fake.requests[0].tools is None
    assert "fenced code block" in fake.requests[0].messages[0].content


@pytest.mark.parametrize("text, error", [
    ("```sql\n-- table: customers\n" + SQL["customers"] + "\n```", "no block for table"),
    (FENCED_OK + "\n```sql\n-- table: orders\n" + SQL["orders"] + "\n```", "more than one block"),
    ("```sql\n" + SQL["customers"] + "\n```", "no `-- table"),
    ("no code at all", "no block for table"),
])
def test_fenced_mode_rejects_bad_answers(text, error):
    with pytest.raises(Malformed, match=error):
        parse_fenced(text, TABLES)


def test_fenced_mode_counts_bad_answers_against_the_attempt():
    agent, _, _ = make([reply(text="no code"), reply(text="still none"), reply(text=FENCED_OK)], use_tools=False)
    result = agent.attempt(1, "go")
    assert result.transforms == SQL and result.malformed == 2


# ============================================================ refusals and timeouts


def test_refusal_and_timeout_fail_the_attempt():
    agent, _, _ = make([ModelRefused("declined")])
    assert agent.attempt(1, "go").failure == "refusal"
    agent, _, _ = make([ModelTimeout("slow")])
    assert agent.attempt(1, "go").failure == "timeout"


# ============================================================ budgets


def test_token_budget_stops_before_the_call():
    agent, fake, _ = make([submit_all()], budget={"max_tokens": 100})
    assert agent.attempt(1, "go").failure == "budget_tokens" and fake.requests == []


def test_cost_budget():
    agent, fake, _ = make([reply(text="no call", tokens=(600_000, 0)), submit_all()],
                          budget={"max_cost_usd": 0.5}, prices={"input": 1.0})
    result = agent.attempt(1, "go")
    assert result.failure == "budget_cost" and len(fake.requests) == 1


def test_cost_budget_refuses_a_call_that_could_cross_it_before_it_is_made():
    # $10 per million output tokens: a full 4,096-token answer could cost ~$0.04, over a $0.03 budget.
    agent, fake, _ = make([submit_all()], budget={"max_cost_usd": 0.03}, prices={"output": 10.0})
    result = agent.attempt(1, "go")
    assert result.failure == "budget_cost" and fake.requests == []


def test_cost_budget_allows_a_call_whose_worst_case_fits():
    agent, fake, _ = make([submit_all()], budget={"max_cost_usd": 0.05}, prices={"output": 10.0})
    assert agent.attempt(1, "go").failure is None and len(fake.requests) == 1


def test_wall_clock_budget():
    ticks = iter(range(0, 10_000, 400))
    agent, fake, _ = make([reply(text="no call"), reply(text="no call"), submit_all()], clock=lambda: next(ticks),
                          budget={"max_wall_seconds": 1000})
    assert agent.attempt(1, "go").failure == "budget_wall_clock" and len(fake.requests) < 3


def test_context_budget():
    agent, fake, _ = make([submit_all()], context_window=4200, max_output_tokens=4096)
    assert agent.attempt(1, "go").failure == "budget_context" and fake.requests == []


# ============================================================ events and context


def test_every_model_call_records_latency_tokens_cost_and_cache_hit_rate():
    agent, _, events = make([reply(call("read_schema", {"side": "target"}), cached=800, latency=1.25), submit_all()],
                            prices={"input": 2.0, "cached_input": 0.5, "output": 10.0})
    agent.attempt(1, "go")
    calls = [p for t, p in events if t == "model_call"]
    assert len(calls) == 2
    assert calls[0]["latency_s"] == 1.25 and calls[0]["cache_hit_rate"] == 0.8
    assert calls[0]["cost_usd"] == pytest.approx((200 * 2.0 + 800 * 0.5 + 200 * 10.0) / 1e6)
    assert calls[1]["cache_hit_rate"] is None  # not reported by the endpoint: not guessed


def test_prefix_is_byte_identical_across_attempts():
    agent, fake, _ = make([submit_all(), submit_all(), submit_all()])
    for n in (1, 2, 3):
        agent.attempt(n, f"attempt {n} feedback")
        agent.record_failure(["orders.row_count"])
    prefixes = {json.dumps([m.__dict__ for m in r.messages[:2]], default=str) for r in fake.requests}
    tools = {json.dumps([t.__dict__ for t in r.tools]) for r in fake.requests}
    assert len(prefixes) == 1 and len(tools) == 1


def test_older_attempts_are_summarized_when_the_context_would_overflow():
    big = "x" * 30_000  # ~8.6k tokens of feedback per attempt
    agent, fake, events = make([submit_all(), submit_all(), submit_all()], context_window=16384, max_output_tokens=1000)
    for n in (1, 2, 3):
        result = agent.attempt(n, f"{big} attempt {n}")
        assert result.failure is None, result
        agent.record_failure(["customers.content_hash"])
    last = fake.requests[-1].messages
    assert any(m.content.startswith("Summary of attempt 1") for m in last)
    assert ("context_compacted", {"attempt": 1}) in events
    assert last[:2] == fake.requests[0].messages[:2]  # the prefix is never summarized


# ============================================================ one statement per table (demo-v2 feedback gap)


TWO_STATEMENTS = ("WITH v AS (SELECT * FROM amigo_landing.orders WHERE id >= :lo AND id < :hi)\n"
                  "INSERT INTO app_next.orders SELECT * FROM v RETURNING 1;\n\n"
                  "INSERT INTO amigo_meta.rejected_rows SELECT :run_id, 'orders', id::text, 'x' "
                  "FROM amigo_landing.orders WHERE id >= :lo AND id < :hi;")


def test_a_transform_with_two_statements_is_rejected_with_the_rule():
    with pytest.raises(Rejected, match="2 SQL statements; submit exactly one statement per table"):
        parse_call(call("submit_transform", {"table": "orders", "sql": TWO_STATEMENTS}), TABLES)
    agent, fake, _events = make([reply(call("submit_transform", {"table": "orders", "sql": TWO_STATEMENTS})),
                                submit_all()])
    result = agent.attempt(1, "go")
    assert result.failure is None and result.malformed == 0  # rejected, then fixed in the same attempt
    tool_results = [m.content for m in fake.requests[1].messages if m.role == "tool"]
    assert any("exactly one statement per table" in t for t in tool_results)


def test_fenced_mode_rejects_two_statements_too():
    text = f"```sql\n-- table: customers\n{SQL['customers']}\n```\n```sql\n-- table: orders\n{TWO_STATEMENTS}\n```"
    with pytest.raises(Rejected, match="exactly one statement"):
        parse_fenced(text, TABLES)


@pytest.mark.parametrize("sql", [
    SQL["orders"] + ";", SQL["orders"] + ";\n-- done", SQL["orders"].replace("*", "'a;b', *"),
    SQL["orders"].replace("*", "$$a;b$$, *"), SQL["orders"] + " /* ; */",
])
def test_semicolons_in_strings_comments_or_at_the_end_are_one_statement(sql):
    parse_call(call("submit_transform", {"table": "orders", "sql": sql}), TABLES)


def test_every_hand_written_transform_is_one_statement():
    from amigo import settings
    from amigo.agent.tools import count_statements
    for path in (settings.REPO_ROOT / "tests" / "planted_bugs").glob("*.sql"):
        assert count_statements(path.read_text()) == 1, path.name


# ============================================================ tool calls the endpoint rejects (demo-v2 harness bug)


def test_a_tool_call_rejected_by_the_endpoint_is_one_malformed_call_and_the_attempt_goes_on():
    from amigo.models import ModelToolCallRejected
    agent, fake, events = make([ModelToolCallRejected("HTTP 400 tool_call_rejected", status=400,
                                                      category="tool_call_rejected"), submit_all()])
    result = agent.attempt(1, "go")
    assert result.failure is None and result.malformed == 1 and len(fake.requests) == 2
    assert [p["kind"] for t, p in events if t == "malformed_call"] == ["rejected_by_endpoint"]
    assert "rejected the tool call" in fake.requests[1].messages[-1].content


def test_endpoint_rejected_calls_count_toward_the_malformed_limit():
    from amigo.models import ModelToolCallRejected
    rejected = ModelToolCallRejected("HTTP 400 tool_call_rejected", status=400, category="tool_call_rejected")
    agent, fake, _ = make([rejected] * 3 + [submit_all()])
    result = agent.attempt(1, "go")
    assert result.failure == "malformed" and len(fake.requests) == 3


# ============================================================ attempts restored after a restart (#9)


def test_restored_attempts_appear_as_summaries_that_follow_later_failures():
    agent, fake, events = make([submit_all()])
    agent.restore(1, {"customers": SQL["customers"]}, ["agent:malformed"])
    agent.restore(2, SQL, [])
    agent.record_failure(["orders.row_count"])  # attempt 2 failed after the restart
    assert agent.attempt(3, "attempt 3 feedback").failure is None
    sent = [m.content for m in fake.requests[0].messages]
    assert sent[2] == "Summary of attempt 1: failed ['agent:malformed']"
    assert sent[3] == "Summary of attempt 2: failed ['orders.row_count']"
    assert sent[4] == "attempt 3 feedback"
    assert not [p for t, p in events if t == "context_compacted"]  # already compact: not compacted again
