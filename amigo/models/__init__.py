"""Provider-neutral model interface. Nothing outside this package knows which
provider sits behind an endpoint; the one adapter speaks the OpenAI-compatible
chat-completions HTTP API."""

from amigo.models.base import (
    Completion,
    Message,
    ModelClient,
    ModelError,
    ModelQuotaExhausted,
    ModelRateLimited,
    ModelRefused,
    ModelRequestTooLarge,
    ModelTimeout,
    ModelToolCallRejected,
    ModelWaitTooLong,
    ToolCall,
    ToolSpec,
)
from amigo.models.endpoints import Endpoint, load_endpoints

__all__ = [
    "Completion", "Endpoint", "Message", "ModelClient", "ModelError", "ModelQuotaExhausted", "ModelRateLimited",
    "ModelRefused", "ModelRequestTooLarge", "ModelTimeout", "ModelToolCallRejected", "ModelWaitTooLong",
    "ToolCall", "ToolSpec", "load_endpoints",
]
