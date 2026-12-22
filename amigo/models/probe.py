"""A short test call to a model endpoint, for the setup page: does it answer, and can it make
tool calls the way Amigo needs. Nothing from the run's data is sent."""

from __future__ import annotations

import json
from collections.abc import Callable

from amigo.models.base import Message, ModelClient, ModelError, ToolSpec
from amigo.models.endpoints import Endpoint

PING = ToolSpec("ping", "Report that the connection works.",
                {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]})
TIMEOUT_S = 60.0


def probe(endpoint: Endpoint, client_factory: Callable[[Endpoint], ModelClient]) -> dict:
    try:
        endpoint.api_key()  # a missing key is said plainly, before any request
    except RuntimeError:
        return {"ok": False, "message": f"The key isn't set yet ({endpoint.api_key_env})."}
    tools = [PING] if endpoint.supports_tools else None
    ask = ("This is a connection test. Call the ping tool with ok set to true." if tools
           else "This is a connection test. Reply with the single word OK.")
    try:
        done = client_factory(endpoint).complete([Message("user", ask)], tools, strict=False,
                                                 timeout_s=min(endpoint.timeout_seconds, TIMEOUT_S))
    except ModelError as exc:
        return {"ok": False, "message": f"The endpoint didn't answer: {exc}."}
    seconds = round(done.latency_s, 1)
    if not tools:
        return {"ok": True, "message": f"{endpoint.model} answered in {seconds} s. It will write transforms "
                                       "as fenced SQL, since tool calls are off for this endpoint."}
    called = [c for c in done.tool_calls if c.name == "ping"]
    try:
        valid = bool(called) and json.loads(called[0].arguments).get("ok") is True
    except (ValueError, AttributeError):
        valid = False
    if valid:
        how = "as text it parsed" if done.tool_calls_from_text else "natively"
        return {"ok": True, "message": f"{endpoint.model} answered in {seconds} s and made a tool call ({how})."}
    return {"ok": False, "message": f"{endpoint.model} answered in {seconds} s but didn't make the tool call. "
                                    "Turn tool calls off for this endpoint, or set the tool call format to text."}
