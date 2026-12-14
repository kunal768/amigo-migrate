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


class ModelError(RuntimeError):
    """The endpoint returned an error or an unreadable response."""


class ModelTimeout(ModelError):
    """A single call exceeded its timeout."""


class ModelRefused(ModelError):
    """The model declined to answer."""


class ModelClient(Protocol):
    def complete(self, messages: list[Message], tools: list[ToolSpec] | None, *, strict: bool,
                 timeout_s: float) -> Completion: ...
