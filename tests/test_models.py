"""The model layer: endpoint config, the OpenAI-compatible adapter, boundaries."""

import json

import httpx
import pytest
from pydantic import ValidationError

from amigo import settings
from amigo.models import Message, ModelError, ModelRefused, ModelTimeout, ToolSpec, load_endpoints
from amigo.models.endpoints import Endpoint, ModelsConfig
from amigo.models.openai_compat import OpenAICompatibleClient
from tests.test_boundaries import imported_modules, python_files

AMIGO = settings.REPO_ROOT / "amigo"


def endpoint(**kw) -> Endpoint:
    return Endpoint(name="ep", base_url="http://model.test/v1", model="m", locality="internal",
                    context_window=8000, **kw)


def client_returning(payload=None, status=200, raise_exc=None, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if raise_exc:
            raise raise_exc
        return httpx.Response(status, json=payload)
    return httpx.MockTransport(handler)


OK = {"model": "m", "choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
    {"id": "t1", "type": "function", "function": {"name": "read_schema", "arguments": "{\"side\": \"source\"}"}}]}}],
      "usage": {"prompt_tokens": 120, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 100}}}


def test_models_toml_loads_and_has_no_keys():
    cfg = load_endpoints(settings.REPO_ROOT / "configs" / "models.toml")
    assert cfg.default_endpoint in cfg.endpoints
    text = (settings.REPO_ROOT / "configs" / "models.toml").read_text()
    assert "api_key =" not in text and "sk-" not in text


def test_an_api_key_field_in_the_file_is_rejected():
    with pytest.raises(ValidationError):
        ModelsConfig.model_validate({"default_endpoint": "x", "endpoints": {"x": {
            "base_url": "http://x", "model": "m", "locality": "external", "context_window": 1000,
            "api_key": "sk-secret"}}})


def test_key_is_read_from_the_named_env_var_at_call_time(monkeypatch):
    seen = []
    ep = endpoint(api_key_env="AMIGO_TEST_KEY")
    monkeypatch.setenv("AMIGO_TEST_KEY", "secret-123")
    OpenAICompatibleClient(ep, client_returning(OK, seen=seen)).complete([Message("user", "hi")], None,
                                                                        strict=False, timeout_s=5)
    assert seen[0].headers["authorization"] == "Bearer secret-123"
    monkeypatch.delenv("AMIGO_TEST_KEY")
    with pytest.raises(RuntimeError, match="AMIGO_TEST_KEY is not set"):
        OpenAICompatibleClient(ep, client_returning(OK)).complete([Message("user", "hi")], None,
                                                                  strict=False, timeout_s=5)


def test_request_shape_and_response_parsing():
    seen = []
    tools = [ToolSpec("read_schema", "d", {"type": "object", "properties": {}})]
    c = OpenAICompatibleClient(endpoint(), client_returning(OK, seen=seen)).complete(
        [Message("system", "s"), Message("user", "u")], tools, strict=True, timeout_s=5)
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/chat/completions"
    assert body["model"] == "m" and body["tool_choice"] == "auto"
    assert body["tools"][0]["function"]["strict"] is True
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert c.tool_calls[0].name == "read_schema" and json.loads(c.tool_calls[0].arguments) == {"side": "source"}
    assert (c.input_tokens, c.cached_tokens, c.output_tokens) == (120, 100, 30)
    assert c.latency_s >= 0


def test_no_strict_flag_unless_supported():
    seen = []
    tools = [ToolSpec("read_schema", "d", {"type": "object", "properties": {}})]
    OpenAICompatibleClient(endpoint(), client_returning(OK, seen=seen)).complete(
        [Message("user", "u")], tools, strict=False, timeout_s=5)
    assert "strict" not in json.loads(seen[0].content)["tools"][0]["function"]


def test_errors_map_to_model_errors():
    msgs = [Message("user", "u")]
    with pytest.raises(ModelTimeout):
        OpenAICompatibleClient(endpoint(), client_returning(raise_exc=httpx.ReadTimeout("slow"))).complete(
            msgs, None, strict=False, timeout_s=1)
    with pytest.raises(ModelError, match="HTTP 500"):
        OpenAICompatibleClient(endpoint(), client_returning({"error": "x"}, status=500)).complete(
            msgs, None, strict=False, timeout_s=1)
    refusal = {"choices": [{"finish_reason": "stop", "message": {"content": None, "refusal": "no"}}]}
    with pytest.raises(ModelRefused):
        OpenAICompatibleClient(endpoint(), client_returning(refusal)).complete(msgs, None, strict=False, timeout_s=1)


def test_cost_from_endpoint_prices():
    ep = endpoint(prices={"input": 3.0, "cached_input": 0.3, "output": 15.0})
    assert ep.cost_usd(1_000_000, 400_000, 100_000) == pytest.approx(0.6 * 3 + 0.4 * 0.3 + 0.1 * 15)
    assert endpoint().cost_usd(1_000_000, None, 1_000_000) == 0  # local: free


PROVIDER_SDKS = ("anthropic", "openai", "litellm", "google", "boto3", "cohere", "mistralai")


def test_no_provider_sdk_is_imported_anywhere():
    offenders = {str(p): sorted(m for m in imported_modules(p) if m.split(".")[0] in PROVIDER_SDKS)
                 for p in python_files(AMIGO)}
    assert not {k: v for k, v in offenders.items() if v}


def test_only_the_models_package_makes_http_calls():
    offenders = [str(p) for p in python_files(AMIGO)
                 if any(m.split(".")[0] in ("httpx", "requests", "urllib") for m in imported_modules(p))
                 and not p.is_relative_to(AMIGO / "models")]
    assert not offenders


# ============================================================ provider error text goes nowhere (demo-v2 harness bug)

SECRET_BODY = ('{"error":{"message":"Rate limit reached for model `m` in organization `org_01SECRETSECRETSECRETSECRET` '
               'service tier `on_demand`. Upgrade at https://console.example.com/settings/billing",'
               '"type":"tokens","code":"rate_limit_exceeded","failed_generation":"{\\"name\\": \\"x\\"}"}}')
LEAKS = ("org_01SECRET", "billing", "console.example.com", "Rate limit reached", "failed_generation")


@pytest.mark.parametrize("status,body", [
    (400, SECRET_BODY.replace("Rate limit reached", "tool_use_failed: Tool call validation failed")),
    (401, SECRET_BODY), (404, SECRET_BODY), (413, SECRET_BODY), (429, SECRET_BODY),
    (429, SECRET_BODY.replace("Rate limit reached", "Rate limit reached on tokens per day (TPD)")),
    (500, SECRET_BODY), (503, SECRET_BODY), (200, '{"unexpected": "org_01SECRETSECRETSECRETSECRET"}'),
    (200, "not json org_01SECRETSECRETSECRETSECRET billing"),
])
def test_provider_error_text_never_leaves_the_adapter(status, body):
    transport = httpx.MockTransport(lambda r: httpx.Response(status, text=body))
    with pytest.raises(ModelError) as exc:
        OpenAICompatibleClient(endpoint(), transport).complete([Message("user", "u")], None, strict=False, timeout_s=5)
    text = str(exc.value)
    assert not any(leak in text for leak in LEAKS), text
    assert exc.value.category and (status == 200 or f"HTTP {status}" in text)


def test_provider_error_text_reaches_no_prompt_event_or_result(monkeypatch):
    """Through the agent: a rejected tool call (the attempt goes on), then a server error (it ends)."""
    from amigo.agent.budget import Budget
    from amigo.agent.loop import Agent

    bodies = [(400, SECRET_BODY.replace("Rate limit reached", "tool_use_failed")), (500, SECRET_BODY)]
    sent = []

    def handler(request):
        sent.append(request.content.decode())
        status, body = bodies.pop(0)
        return httpx.Response(status, text=body)

    ep = endpoint()
    events = []
    budget = Budget(max_tokens=10**6, max_cost_usd=1.0, max_wall_seconds=600, context_limit_tokens=5000,
                    max_output_tokens=ep.max_output_tokens)
    agent = Agent(OpenAICompatibleClient(ep, httpx.MockTransport(handler)), ep, ["customers", "orders"],
                  read_schema=lambda s: s, summarize=lambda *a: "", budget=budget,
                  on_event=lambda t, p: events.append((t, p)), use_tools=True, sleep=lambda s: None)
    agent.start("PREFIX")
    result = agent.attempt(1, "go")
    assert result.failure == "model_error" and result.detail == "HTTP 500 server_error"
    everything = " ".join(sent) + json.dumps(events) + result.detail
    assert not any(leak in everything for leak in LEAKS)
