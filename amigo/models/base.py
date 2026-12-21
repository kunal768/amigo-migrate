"""The interface every model adapter implements."""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["system", "user", "assistant", "tool"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text exactly as the model produced it; validated by the caller


@dataclass(frozen=True)
class Message:
    role: Role
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None  # for role == "tool"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    input_tokens: int = 0
    cached_tokens: int | None = None  # None: the endpoint doesn't report caching
    output_tokens: int = 0
    latency_s: float = 0.0
    model: str = ""
    tool_calls_from_text: bool = False  # parsed from the reply text (tool_call_format = "text_json")
    # What the endpoint said about its rate limits on this response (x-ratelimit-* headers), if anything:
    # remaining_tokens, reset_tokens_s, remaining_requests, reset_requests_s.
    rate_limit: dict[str, float] = field(default_factory=dict)


class ModelError(RuntimeError):
    """The endpoint returned an error or an unreadable response.

    The message is Amigo's own short text (a category and an HTTP status), never the
    provider's error body: that can carry account details and goes nowhere."""

    def __init__(self, message: str, *, status: int | None = None, category: str = "model_error"):
        super().__init__(message)
        self.status, self.category = status, category


class ModelTimeout(ModelError):
    """A single call exceeded its timeout."""


class ModelRefused(ModelError):
    """The model declined to answer."""


class ModelRateLimited(ModelError):
    """HTTP 429 or 503: try again later. `hints` holds any wait the endpoint suggested, in seconds:
    retry_after (Retry-After header), retry_delay (in the error body), reset_tokens / reset_requests
    (x-ratelimit-reset-*, only when the matching remaining count is 0)."""

    def __init__(self, status: int, category: str = "rate_limited", hints: dict[str, float] | None = None):
        super().__init__(f"HTTP {status} {category}", status=status, category=category)
        self.hints = hints or {}


class ModelRequestTooLarge(ModelError):
    """One request is larger than the endpoint's per-minute token limit: retrying can never succeed."""


class ModelQuotaExhausted(ModelError):
    """A daily quota is used up: retrying within this run can't succeed."""


class ModelToolCallRejected(ModelError):
    """The endpoint itself rejected a tool call the model produced (e.g. an unknown tool name).
    It's a malformed call: the attempt goes on, and it counts toward the malformed-call limit."""


class ModelWaitTooLong(ModelError):
    """The wait a rate limit asks for would run past the run's wall-clock budget."""


class ModelClient(Protocol):
    def complete(self, messages: list[Message], tools: list[ToolSpec] | None, *, strict: bool,
                 timeout_s: float) -> Completion: ...
