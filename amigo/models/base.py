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
    # What the endpoint said about its rate limits on this response (x-ratelimit-* headers), if anything:
    # remaining_tokens, reset_tokens_s, remaining_requests, reset_requests_s.
    rate_limit: dict[str, float] = field(default_factory=dict)


class ModelError(RuntimeError):
    """The endpoint returned an error or an unreadable response."""


class ModelTimeout(ModelError):
    """A single call exceeded its timeout."""


class ModelRefused(ModelError):
    """The model declined to answer."""


class ModelRateLimited(ModelError):
    """HTTP 429 or 503: try again later. `hints` holds any wait the endpoint suggested, in seconds:
    retry_after (Retry-After header), retry_delay (in the error body), reset_tokens / reset_requests
    (x-ratelimit-reset-*, only when the matching remaining count is 0)."""

    def __init__(self, status: int, detail: str, hints: dict[str, float] | None = None):
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.hints = status, hints or {}


class ModelRequestTooLarge(ModelError):
    """One request is larger than the endpoint's per-minute token limit: retrying can never succeed."""


class ModelQuotaExhausted(ModelError):
    """A daily quota is used up: retrying within this run can't succeed."""


class ModelWaitTooLong(ModelError):
    """The wait a rate limit asks for would run past the run's wall-clock budget."""


class ModelClient(Protocol):
    def complete(self, messages: list[Message], tools: list[ToolSpec] | None, *, strict: bool,
                 timeout_s: float) -> Completion: ...
