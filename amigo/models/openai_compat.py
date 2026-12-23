"""The one adapter: OpenAI-compatible chat completions over HTTP.

Works with Ollama, vLLM, LM Studio, llama.cpp server, OpenAI, OpenRouter, and
LiteLLM in front of Bedrock / Vertex / Azure / Anthropic.
"""

import time
import uuid
from typing import Any

import httpx

from amigo.models.base import (
    Completion,
    Message,
    ModelError,
    ModelQuotaExhausted,
    ModelRateLimited,
    ModelRefused,
    ModelRequestTooLarge,
    ModelTimeout,
    ModelToolCallRejected,
    ToolCall,
    ToolSpec,
)
from amigo.models.endpoints import Endpoint
from amigo.models.ratelimit import classify_error, limits_from_headers
from amigo.models.text_tools import parse_text_tool_calls


class OpenAICompatibleClient:
    def __init__(self, endpoint: Endpoint, transport: httpx.BaseTransport | None = None):
        self.endpoint = endpoint
        self._http = httpx.Client(base_url=endpoint.base_url.rstrip("/"), transport=transport)

    def complete(self, messages: list[Message], tools: list[ToolSpec] | None, *, strict: bool,
                 timeout_s: float) -> Completion:
        body: dict[str, Any] = {
            "model": self.endpoint.model,
            "messages": [_message_json(m) for m in messages],
            "max_tokens": self.endpoint.max_output_tokens,
        }
        if self.endpoint.temperature is not None:
            body["temperature"] = self.endpoint.temperature
        if self.endpoint.seed is not None:
            body["seed"] = self.endpoint.seed
        if tools:
            body["tools"] = [_tool_json(t, strict) for t in tools]
            body["tool_choice"] = "auto"
        headers = {}
        if key := self.endpoint.api_key():
            headers["Authorization"] = f"Bearer {key}"
        started = time.monotonic()
        try:
            resp = self._http.post("/chat/completions", json=body, headers=headers, timeout=timeout_s)
        except httpx.TimeoutException as exc:
            raise ModelTimeout(f"no response within {timeout_s:.0f}s") from exc
        except httpx.HTTPError as exc:  # the exception's text names hosts and paths: keep only its kind
            raise ModelError(f"connection_error ({type(exc).__name__})", category="connection_error") from exc
        latency = time.monotonic() - started
        if resp.status_code >= 400:
            raise _error(resp)
        try:
            data = resp.json()
        except ValueError as exc:
            raise ModelError(f"HTTP {resp.status_code} unexpected_response (not JSON)", status=resp.status_code,
                             category="unexpected_response") from exc
        completion = _parse(data, latency)
        if tools and not completion.tool_calls and self.endpoint.tool_call_format == "text_json":
            calls, rest = parse_text_tool_calls(completion.text)
            if calls:
                completion.tool_calls, completion.text, completion.tool_calls_from_text = calls, rest, True
        completion.rate_limit = limits_from_headers(resp.headers)
        return completion


def _error(resp: httpx.Response) -> ModelError:
    """A category and the status code. The provider's error body stays here."""
    status = resp.status_code
    kind, hints = classify_error(status, resp.headers, resp.text)
    if kind == "too_large":
        return ModelRequestTooLarge(f"HTTP {status} request_too_large: the request alone is larger than the "
                                    "endpoint's per-minute limit", status=status, category=kind)
    if kind == "daily_quota":
        return ModelQuotaExhausted(f"HTTP {status} daily_quota: the endpoint's daily quota is used up",
                                   status=status, category=kind)
    if kind in ("rate_limited", "unavailable"):
        return ModelRateLimited(status, kind, hints)
    if kind == "tool_call_rejected":
        return ModelToolCallRejected(f"HTTP {status} tool_call_rejected", status=status, category=kind)
    return ModelError(f"HTTP {status} {kind}", status=status, category=kind)


def _message_json(m: Message) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        out["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
            for c in m.tool_calls
        ]
    if m.tool_call_id:
        out["tool_call_id"] = m.tool_call_id
    return out


def _tool_json(t: ToolSpec, strict: bool) -> dict[str, Any]:
    fn: dict[str, Any] = {"name": t.name, "description": t.description, "parameters": t.parameters}
    if strict:
        fn["strict"] = True
    return {"type": "function", "function": fn}


def _parse(data: dict[str, Any], latency: float) -> Completion:
    try:
        choice = data["choices"][0]
        msg = choice["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("unexpected_response (no choices[0].message)", category="unexpected_response") from exc
    if msg.get("refusal") or choice.get("finish_reason") == "content_filter":
        raise ModelRefused(msg.get("refusal") or "content filtered")
    calls = [
        ToolCall(id=c.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                 name=(c.get("function") or {}).get("name", ""),
                 arguments=(c.get("function") or {}).get("arguments") or "")
        for c in msg.get("tool_calls") or []
    ]
    usage = data.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}
    return Completion(
        text=msg.get("content") or "",
        tool_calls=calls,
        finish_reason=choice.get("finish_reason") or "stop",
        input_tokens=usage.get("prompt_tokens", 0),
        cached_tokens=details.get("cached_tokens"),
        output_tokens=usage.get("completion_tokens", 0),
        latency_s=latency,
        model=data.get("model", ""),
    )
