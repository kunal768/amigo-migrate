"""tool_call_format = "text_json": tool calls written as JSON in the reply text are parsed
into tool calls, and then validated exactly like native ones (issue #7)."""

import json

import httpx
import pytest

from amigo.agent.budget import Budget
from amigo.agent.loop import Agent
from amigo.models import Message, ToolSpec
from amigo.models.endpoints import Endpoint
from amigo.models.openai_compat import OpenAICompatibleClient
from amigo.models.text_tools import parse_text_tool_calls

TABLES = ["customers", "orders"]
SQL = {t: f"INSERT INTO app_next.{t} SELECT * FROM amigo_landing.{t} WHERE id >= :lo AND id < :hi" for t in TABLES}
TOOLS = [ToolSpec("read_schema", "d", {"type": "object", "properties": {}})]


def as_text(name: str, arguments) -> str:
    return json.dumps({"name": name, "arguments": arguments})


def endpoint(**kw) -> Endpoint:
    return Endpoint(name="ep", base_url="http://model.test/v1", model="m", locality="internal",
                    context_window=32000, **kw)


def text_response(text: str) -> dict:
    return {"model": "m", "choices": [{"finish_reason": "stop", "message": {"content": text}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


def complete(ep: Endpoint, text: str, tools=TOOLS):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=text_response(text)))
    return OpenAICompatibleClient(ep, transport).complete([Message("user", "u")], tools, strict=False, timeout_s=5)


# ------------------------------------------------------------ the parser


def test_a_bare_json_call_is_parsed():
    calls, rest = parse_text_tool_calls(as_text("read_schema", {"side": "source"}))
    assert [(c.name, json.loads(c.arguments)) for c in calls] == [("read_schema", {"side": "source"})]
    assert rest == ""


def test_calls_in_fences_or_tool_call_tags_and_prose_around_them():
    text = (f"I'll look at the source first.\n```json\n{as_text('read_schema', {'side': 'source'})}\n```\n"
            f"<tool_call>{as_text('read_schema', {'side': 'target'})}</tool_call>\nThen I'll write the SQL.")
    calls, rest = parse_text_tool_calls(text)
    assert [json.loads(c.arguments)["side"] for c in calls] == ["source", "target"]
    assert len({c.id for c in calls}) == 2
    assert rest == "I'll look at the source first.\n\n\nThen I'll write the SQL."


def test_arguments_written_as_a_json_string_are_kept_as_written():
    raw = json.dumps({"table": "orders", "sql": SQL["orders"]})
    calls, _ = parse_text_tool_calls(json.dumps({"name": "submit_transform", "arguments": raw}))
    assert calls[0].arguments == raw


def test_sql_with_braces_inside_a_call_does_not_split_it():
    sql = SQL["orders"] + " AND note <> '{not json}'"
    calls, _ = parse_text_tool_calls(as_text("submit_transform", {"table": "orders", "sql": sql}))
    assert len(calls) == 1 and json.loads(calls[0].arguments)["sql"] == sql


@pytest.mark.parametrize("text", [
    "no json here",
    '{"name": "read_schema"}',                                        # no arguments
    '{"name": "read_schema", "arguments": {}, "extra": 1}',           # extra key
    '{"name": 3, "arguments": {}}',                                   # name not a string
    '{"name": "read_schema", "arguments": [1]}',                      # arguments not an object or string
    '{"function": {"name": "read_schema", "arguments": "{}"}}',       # not the shape this setting parses
    '{"name": "read_schema", "arguments": {"side": "source"}',        # cut off
])
def test_text_that_is_not_a_call_is_left_alone(text):
    assert parse_text_tool_calls(text) == ([], text)


# ------------------------------------------------------------ the adapter


def test_text_json_endpoint_returns_parsed_calls():
    c = complete(endpoint(tool_call_format="text_json"), as_text("read_schema", {"side": "source"}))
    assert [x.name for x in c.tool_calls] == ["read_schema"] and c.tool_calls_from_text and c.text == ""


def test_native_is_the_default_and_leaves_text_alone():
    text = as_text("read_schema", {"side": "source"})
    c = complete(endpoint(), text)
    assert endpoint().tool_call_format == "native"
    assert c.tool_calls == [] and c.text == text and not c.tool_calls_from_text


def test_no_parsing_when_no_tools_were_offered():
    text = as_text("read_schema", {"side": "source"})
    c = complete(endpoint(tool_call_format="text_json"), text, tools=None)
    assert c.tool_calls == [] and c.text == text


def test_native_calls_win_over_text():
    data = {"model": "m", "choices": [{"finish_reason": "tool_calls", "message": {
        "content": as_text("read_schema", {"side": "target"}),
        "tool_calls": [{"id": "t1", "type": "function",
                        "function": {"name": "read_schema", "arguments": '{"side": "source"}'}}]}}]}
    ep = endpoint(tool_call_format="text_json")
    c = OpenAICompatibleClient(ep, httpx.MockTransport(lambda r: httpx.Response(200, json=data))).complete(
        [Message("user", "u")], TOOLS, strict=False, timeout_s=5)
    assert [json.loads(x.arguments) for x in c.tool_calls] == [{"side": "source"}] and not c.tool_calls_from_text


def test_an_unknown_value_is_rejected():
    with pytest.raises(ValueError):
        endpoint(tool_call_format="xml")


# ------------------------------------------------------------ through the agent


def run_agent(replies: list[str], **endpoint_kw):
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=text_response(replies.pop(0)))

    ep = endpoint(**endpoint_kw)
    events: list[tuple[str, dict]] = []
    budget = Budget(max_tokens=10**6, max_cost_usd=1.0, max_wall_seconds=600, context_limit_tokens=20000,
                    max_output_tokens=ep.max_output_tokens)
    agent = Agent(OpenAICompatibleClient(ep, httpx.MockTransport(handler)), ep, TABLES,
                  read_schema=lambda side: f"<schema {side}>", summarize=lambda *a: "", budget=budget,
                  on_event=lambda t, p: events.append((t, p)), use_tools=True, sleep=lambda s: None)
    agent.start("PREFIX")
    return agent.attempt(1, "go"), sent, events


def test_an_attempt_completes_with_calls_written_as_text():
    replies = [as_text("read_schema", {"side": "source"}),
               "\n".join(as_text("submit_transform", {"table": t, "sql": SQL[t]}) for t in TABLES)]
    result, sent, events = run_agent(replies, tool_call_format="text_json")
    assert result.failure is None and result.transforms == SQL
    # The second request replays the first call as a native tool call with its tool result.
    history = sent[1]["messages"]
    assert history[-2]["tool_calls"][0]["function"]["name"] == "read_schema"
    call_id = history[-2]["tool_calls"][0]["id"]
    assert history[-1] == {"role": "tool", "content": "<schema source>", "tool_call_id": call_id}
    assert [p["tool_calls_from_text"] for t, p in events if t == "model_call"] == [True, True]


def test_text_calls_are_validated_like_native_ones():
    bad = as_text("read_file", {"path": "configs/demo.toml"})
    unbounded = as_text("submit_transform", {"table": "customers", "sql": "INSERT INTO app_next.customers SELECT 1"})
    result, _, events = run_agent([bad, unbounded, bad, bad], tool_call_format="text_json",
                                  max_malformed_calls_per_attempt=3)
    assert result.failure == "malformed"
    kinds = [(p.get("kind"), p.get("tool")) for t, p in events if t == "malformed_call"]
    assert kinds == [("invalid_call", "read_file")] * 3
    rejected = [p for t, p in events if t == "tool_call" and not p["ok"]]
    assert len(rejected) == 1 and ":lo" in rejected[0]["error"]


def test_native_endpoint_still_counts_text_calls_as_malformed():
    result, _, events = run_agent([as_text("read_schema", {"side": "source"})] * 3)
    assert result.failure == "malformed"
    assert {p["kind"] for t, p in events if t == "malformed_call"} == {"tool_call_as_text"}
