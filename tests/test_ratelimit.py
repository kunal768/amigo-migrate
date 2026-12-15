"""Rate limits: 429/503 retries with backoff, pacing, oversize requests and daily quotas.

Retries are not malformed calls and not failed attempts, but every wait counts
toward the run's wall-clock budget and is recorded as an event."""

import json

import httpx
import pytest

from amigo.agent.budget import Budget
from amigo.agent.loop import Agent
from amigo.models import (
    Completion,
    Message,
    ModelQuotaExhausted,
    ModelRateLimited,
    ModelRequestTooLarge,
    ToolCall,
)
from amigo.models import ratelimit
from amigo.models.endpoints import Endpoint
from amigo.models.fake import FakeModelClient
from amigo.models.openai_compat import OpenAICompatibleClient

TABLES = ["customers", "orders"]
SQL = {t: f"INSERT INTO app_next.{t} SELECT * FROM amigo_landing.{t} WHERE id >= :lo AND id < :hi" for t in TABLES}


@pytest.fixture(autouse=True)
def fresh_pacers():
    ratelimit._pacers.clear()
    yield
    ratelimit._pacers.clear()


class FakeTime:
    """A clock that only moves when something sleeps."""

    def __init__(self):
        self.t, self.slept = 0.0, []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def submit_all(rate_limit=None) -> Completion:
    calls = [ToolCall(f"s{i}", "submit_transform", json.dumps({"table": t, "sql": SQL[t]}))
             for i, t in enumerate(TABLES)]
    return Completion(text="", tool_calls=calls, input_tokens=1000, output_tokens=200,
                      rate_limit=rate_limit or {})


def make(script, max_wall=1800.0, **endpoint_kw):
    ep = Endpoint(name="ep", base_url="https://api.provider.test/v1", model="m", locality="external",
                  context_window=endpoint_kw.pop("context_window", 32000), **endpoint_kw)
    ft, fake, events = FakeTime(), FakeModelClient(script), []
    budget = Budget(max_tokens=1_000_000, max_cost_usd=100.0, max_wall_seconds=max_wall,
                    context_limit_tokens=ep.prompt_token_limit(0.9), max_output_tokens=ep.max_output_tokens,
                    clock=ft.now)
    agent = Agent(fake, ep, TABLES, read_schema=lambda side: f"<schema {side}>",
                  summarize=lambda n, tr, failed: f"Summary {n}", budget=budget,
                  on_event=lambda t, p: events.append((t, p)), use_tools=True, sleep=ft.sleep)
    agent.start("PREFIX: task + schemas")
    return agent, fake, events, ft


def of(events, kind):
    return [p for t, p in events if t == kind]


# ============================================================ retrying 429 / 503


def test_429_with_retry_after_waits_that_long_and_is_not_a_failure():
    agent, fake, events, ft = make([ModelRateLimited(429, "slow down", {"retry_after": 12.0}), submit_all()])
    result = agent.attempt(1, "go")
    assert result.failure is None and result.malformed == 0 and len(fake.requests) == 2
    assert 12.0 <= ft.slept[0] <= 13.0  # the endpoint's wait, plus a little jitter
    [retry] = of(events, "model_retry")
    assert retry["provider"] == "api.provider.test" and retry["status"] == 429
    assert retry["source"] == "retry_after" and retry["wait_s"] == pytest.approx(ft.slept[0], abs=1e-3)
    assert not of(events, "malformed_call")


def test_429_without_retry_after_backs_off_exponentially_with_jitter():
    agent, fake, events, ft = make([ModelRateLimited(429), ModelRateLimited(429), ModelRateLimited(429),
                                    submit_all()])
    assert agent.attempt(1, "go").failure is None
    assert [r["source"] for r in of(events, "model_retry")] == ["backoff"] * 3
    assert [r["status"] for r in of(events, "model_retry")] == [429, 429, 429]
    for n, wait in enumerate(ft.slept, 1):  # 2s, 4s, 8s ceilings, each jittered into [50%, 100%]
        ceiling = ratelimit.BACKOFF_BASE_S * 2 ** (n - 1)
        assert ceiling / 2 <= wait <= ceiling


def test_503_has_its_own_retry_cap_and_backoff():
    """Some free tiers count a 503 against the daily request quota: few retries, long waits."""
    agent, fake, events, ft = make([ModelRateLimited(503, "unavailable")] * 3 + [submit_all()],
                                   max_unavailable_retries=2, unavailable_backoff_s=60.0)
    result = agent.attempt(1, "go")
    assert result.failure == "model_error" and result.detail == "HTTP 503 unavailable after 2 retries"
    assert len(fake.requests) == 3 and len(ft.slept) == 2
    assert 30.0 <= ft.slept[0] <= 60.0 and 60.0 <= ft.slept[1] <= 120.0
    # 429s keep their own count: two 503s don't use up the 429 retries.
    agent, fake, events, ft = make([ModelRateLimited(503), ModelRateLimited(429), ModelRateLimited(503),
                                    ModelRateLimited(429), submit_all()], max_unavailable_retries=2,
                                   max_rate_limit_retries=2)
    assert agent.attempt(1, "go").failure is None and len(fake.requests) == 5


def test_retry_waits_count_toward_the_wall_clock_budget():
    agent, fake, events, ft = make([ModelRateLimited(429, "x", {"retry_after": 30.0})] * 10 + [submit_all()],
                                   max_wall=100.0)
    result = agent.attempt(1, "go")
    assert result.failure == "budget_wall_clock" and "wall-clock" in result.detail
    assert sum(ft.slept) < 100.0  # it never sleeps past the budget
    assert len(of(events, "model_retry")) == len(ft.slept) == 3


def test_a_wait_longer_than_the_remaining_budget_fails_without_sleeping():
    agent, fake, events, ft = make([ModelRateLimited(429, "x", {"retry_after": 3600.0}), submit_all()],
                                   max_wall=600.0)
    assert agent.attempt(1, "go").failure == "budget_wall_clock"
    assert ft.slept == [] and len(fake.requests) == 1


def test_retries_are_capped_per_call():
    agent, fake, _, _ = make([ModelRateLimited(429, "x")] * 3, max_rate_limit_retries=2)
    result = agent.attempt(1, "go")
    assert result.failure == "model_error" and "after 2 retries" in result.detail and len(fake.requests) == 3


# ============================================================ requests that can never succeed


def test_an_oversized_request_fails_before_sending_and_is_never_retried():
    agent, fake, events, ft = make([submit_all()], tokens_per_minute=5)
    result = agent.attempt(1, "go")
    assert result.failure == "request_too_large" and "tokens per minute" in result.detail
    assert fake.requests == [] and ft.slept == [] and not of(events, "model_retry")


def test_an_endpoint_saying_too_large_fails_the_attempt_without_retries():
    agent, fake, events, ft = make([ModelRequestTooLarge("HTTP 413: too large"), submit_all()])
    assert agent.attempt(1, "go").failure == "request_too_large"
    assert len(fake.requests) == 1 and ft.slept == []


def test_a_used_up_daily_quota_fails_without_retries():
    agent, fake, _, ft = make([ModelQuotaExhausted("daily quota used up"), submit_all()])
    assert agent.attempt(1, "go").failure == "quota_exhausted"
    assert len(fake.requests) == 1 and ft.slept == []


def test_prompt_budget_stays_under_the_per_minute_limit():
    ep = Endpoint(base_url="http://x", model="m", locality="external", context_window=131072,
                  tokens_per_minute=8000, max_output_tokens=4096)
    assert ep.prompt_token_limit(0.9) == 7000
    unlimited = ep.model_copy(update={"tokens_per_minute": None})
    assert unlimited.prompt_token_limit(0.9) == int(131072 * 0.9) - 4096


# ============================================================ pacing


def test_min_request_interval_spaces_requests():
    agent, fake, events, ft = make([Completion(text="no call"), submit_all()], min_request_interval_s=15.0)
    agent.attempt(1, "go")
    assert ft.slept == [15.0]
    [paced] = of(events, "model_paced")
    assert paced["reason"] == "min_request_interval" and paced["status"] is None


def test_waits_for_the_token_window_when_the_next_prompt_would_not_fit():
    low = {"remaining_tokens": 10, "reset_tokens_s": 20.0}
    agent, fake, events, ft = make([Completion(text="no call", rate_limit=low), submit_all()])
    agent.attempt(1, "go")
    assert ft.slept == [20.0] and of(events, "model_paced")[0]["reason"] == "tokens_per_minute"


# ============================================================ reading the endpoint's signals (adapter)


def ep(**kw) -> Endpoint:
    return Endpoint(name="ep", base_url="http://model.test/v1", model="m", locality="internal",
                    context_window=8000, **kw)


def respond(status, body, headers=None):
    text = body if isinstance(body, str) else json.dumps(body)
    return httpx.MockTransport(lambda r: httpx.Response(status, text=text, headers=headers or {}))


def call(transport):
    return OpenAICompatibleClient(ep(), transport).complete([Message("user", "u")], None, strict=False, timeout_s=5)


def test_adapter_reads_retry_after_and_ratelimit_headers():
    with pytest.raises(ModelRateLimited) as exc:
        call(respond(429, {"error": {"message": "Rate limit reached"}}, {
            "retry-after": "7", "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "6.5s",
            "x-ratelimit-remaining-requests": "40", "x-ratelimit-reset-requests": "2m59.56s"}))
    assert exc.value.status == 429
    assert exc.value.hints == {"retry_after": 7.0, "reset_tokens": 6.5}  # requests not at 0: no hint


def test_adapter_reads_a_retry_delay_from_the_error_body():
    body = [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded per minute.",
                       "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "31s"}]}}]
    with pytest.raises(ModelRateLimited) as exc:
        call(respond(429, body))
    assert exc.value.hints == {"retry_delay": 31.0}
    with pytest.raises(ModelRateLimited) as exc:
        call(respond(503, {"error": {"message": "overloaded"}}))
    assert exc.value.status == 503 and exc.value.hints == {}


@pytest.mark.parametrize("status,message", [
    (413, "Request too large for model on tokens per minute (TPM): Limit 8000, Requested 9133"),
    (429, "Request too large for model `m` on tokens per minute (TPM): Limit 8000, Requested 9133, "
          "please reduce your message size and try again."),
])
def test_adapter_reports_requests_larger_than_the_whole_limit(status, message):
    with pytest.raises(ModelRequestTooLarge):
        call(respond(status, {"error": {"message": message}}))


@pytest.mark.parametrize("message", [
    # demo-v2, qwen3.8-27b: the same max_tokens succeeded on later calls. Output tokens are an estimate.
    "Request too large for model `qwen/qwen3.8-27b` in organization `org_0000000000000000000000000x` service "
    "tier `on_demand` on output tokens per minute (OTPM): Limit 1000, Requested 1606. The request's expected "
    "output tokens exceed the enforced limit; reduce max_tokens (or the request's expected output) and try again.",
    # a per-minute limit the request fits under, just not right now
    "Request too large for model `m` on tokens per minute (TPM): Limit 8000, Requested 7900, "
    "please reduce your message size and try again.",
])
def test_per_minute_429s_are_retryable_even_when_worded_as_too_large(message):
    with pytest.raises(ModelRateLimited) as exc:
        call(respond(429, {"error": {"message": message, "type": "tokens", "code": "rate_limit_exceeded"}}))
    assert exc.value.hints == {"per_minute": ratelimit.PER_MINUTE_WAIT_S}


def test_a_per_minute_429_is_retried_through_the_agent():
    otpm = ModelRateLimited(429, "rate_limited", {"per_minute": ratelimit.PER_MINUTE_WAIT_S})
    agent, fake, events, ft = make([otpm, submit_all()])
    result = agent.attempt(1, "go")
    assert result.failure is None and len(fake.requests) == 2
    assert of(events, "model_retry")[0]["source"] == "per_minute" and ft.slept[0] >= ratelimit.PER_MINUTE_WAIT_S


@pytest.mark.parametrize("message", [
    "Rate limit reached for model on tokens per day (TPD): Limit 200000, Used 199990",
    "Quota exceeded for quota id GenerateRequestsPerDayPerProjectPerModel-FreeTier",
])
def test_adapter_reports_a_used_up_daily_quota(message):
    with pytest.raises(ModelQuotaExhausted):
        call(respond(429, {"error": {"message": message}}))


def test_successful_responses_carry_the_rate_limit_headers():
    ok = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}], "usage": {}}
    c = call(respond(200, ok, {"x-ratelimit-remaining-tokens": "7927", "x-ratelimit-reset-tokens": "547ms"}))
    assert c.rate_limit == {"remaining_tokens": 7927.0, "reset_tokens_s": 0.547}


@pytest.mark.parametrize("text,seconds", [("2m59.56s", 179.56), ("7.66s", 7.66), ("547ms", 0.547),
                                          ("1h2m", 3720.0), ("30", 30.0), ("soon", None), ("", None)])
def test_parse_duration(text, seconds):
    assert ratelimit.parse_duration(text) == (pytest.approx(seconds) if seconds is not None else None)
