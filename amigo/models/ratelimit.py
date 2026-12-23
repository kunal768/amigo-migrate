"""Rate limits: reading what an endpoint says about them, pacing, and retrying 429/503.

Everything provider-shaped about rate limits (header names, error wording) stays
in this module. Callers get one function, `complete_with_retry`, plus the
exceptions in `amigo.models.base`.

- HTTP 429 and 503 are retried with exponential backoff and jitter. A wait the
  endpoint asks for (Retry-After, a retry delay in the error body, or an
  x-ratelimit-reset-* header whose remaining count is 0) is honoured instead.
- Every wait is reported through `on_wait` before sleeping, and a wait that
  would run past the caller's remaining wall-clock time raises ModelWaitTooLong
  instead of sleeping.
- A prompt larger than the endpoint's tokens_per_minute is refused before it is
  sent (ModelRequestTooLarge); an endpoint that says so itself (HTTP 413, or
  "request too large") gets the same error, never a retry.
- A daily quota that is used up raises ModelQuotaExhausted, never a retry.
"""

import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Literal
from urllib.parse import urlparse

from amigo.models.base import (
    Completion,
    Message,
    ModelClient,
    ModelError,
    ModelRateLimited,
    ModelRequestTooLarge,
    ModelWaitTooLong,
    ToolSpec,
)
from amigo.models.endpoints import Endpoint

BACKOFF_BASE_S = 2.0
BACKOFF_CAP_S = 60.0

ErrorKind = Literal["rate_limited", "unavailable", "too_large", "daily_quota", "tool_call_rejected",
                    "auth_error", "server_error", "client_error"]

_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_TOO_LARGE = re.compile(r"request too large|reduce your message size", re.IGNORECASE)
_DAILY = re.compile(r"per day|PerDay|\((?:TPD|RPD)\)", re.IGNORECASE)
_PER_MINUTE = re.compile(r"per minute|PerMinute|\((?:TPM|RPM|ITPM|OTPM)\)", re.IGNORECASE)
# "on tokens per minute (TPM): Limit 8000, Requested 9133": the request itself, against the whole limit.
# Output-token limits (OTPM) count an estimate of output that varies call to call, so they are never "too large".
_TPM_REQUEST = re.compile(r"\(TPM\):\s*Limit\s+(\d+),\s*Requested\s+(\d+)")
_TOOL_REJECTED = re.compile(r"tool_use_failed|tool call validation failed", re.IGNORECASE)
_BODY_DELAY = re.compile(r'"retryDelay"\s*:\s*"([\d.]+)s"|(?:retry|try again) in ((?:\d+(?:\.\d+)?(?:ms|h|m|s))+)',
                         re.IGNORECASE)
PER_MINUTE_WAIT_S = 15.0  # a per-minute limit with no suggested wait: a quarter of the window


# ---------------------------------------------------------------- reading the endpoint's signals


def parse_duration(text: str | None) -> float | None:
    """'2m59.56s', '7.66s', '547ms', '1h2m', or plain seconds ('30') -> seconds."""
    if not text:
        return None
    text = text.strip()
    try:
        return float(text)
    except ValueError:
        pass
    parts = _DURATION_PART.findall(text)
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    scale = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    return sum(float(n) * scale[u] for n, u in parts)


def _retry_after(value: str | None) -> float | None:
    """Retry-After is either seconds or an HTTP date."""
    if not value:
        return None
    seconds = parse_duration(value)
    if seconds is not None:
        return max(0.0, seconds)
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def limits_from_headers(headers: Mapping[str, str]) -> dict[str, float]:
    """x-ratelimit-* headers, when present, as numbers (durations in seconds)."""
    out: dict[str, float] = {}
    for key, header, parse in [
        ("remaining_tokens", "x-ratelimit-remaining-tokens", _number),
        ("reset_tokens_s", "x-ratelimit-reset-tokens", parse_duration),
        ("remaining_requests", "x-ratelimit-remaining-requests", _number),
        ("reset_requests_s", "x-ratelimit-reset-requests", parse_duration),
    ]:
        value = parse(headers.get(header))
        if value is not None:
            out[key] = value
    return out


def _number(text: str | None) -> float | None:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


def classify_error(status: int, headers: Mapping[str, str], body: str) -> tuple[ErrorKind, dict[str, float]]:
    """What an HTTP error means, and any wait the endpoint suggested. The body is read here and
    nowhere else: callers get a category and a status code, never the provider's text."""
    if status == 413:
        return "too_large", {}
    if status == 400 and _TOOL_REJECTED.search(body):
        return "tool_call_rejected", {}
    if status in (401, 403):
        return "auth_error", {}
    if status not in (429, 503):
        return ("server_error" if status >= 500 else "client_error"), {}
    if status == 429 and _DAILY.search(body):
        return "daily_quota", {}
    if status == 429 and (m := _TPM_REQUEST.search(body)) and int(m.group(2)) > int(m.group(1)):
        return "too_large", {}  # this one request is bigger than the whole per-minute limit
    hints: dict[str, float] = {}
    if (ra := _retry_after(headers.get("retry-after"))) is not None:
        hints["retry_after"] = ra
    if m := _BODY_DELAY.search(body):
        delay = float(m.group(1)) if m.group(1) else parse_duration(m.group(2))
        if delay is not None:
            hints["retry_delay"] = delay
    limits = limits_from_headers(headers)
    if limits.get("remaining_tokens") == 0 and "reset_tokens_s" in limits:
        hints["reset_tokens"] = limits["reset_tokens_s"]
    if limits.get("remaining_requests") == 0 and "reset_requests_s" in limits:
        hints["reset_requests"] = limits["reset_requests_s"]
    if not hints and status == 429 and (_PER_MINUTE.search(body) or _TOO_LARGE.search(body)):
        hints["per_minute"] = PER_MINUTE_WAIT_S
    return ("unavailable" if status == 503 else "rate_limited"), hints


def provider_of(endpoint: Endpoint) -> str:
    """The host behind an endpoint, for events. Callers never branch on it."""
    return urlparse(endpoint.base_url).hostname or endpoint.base_url


def kind_of(endpoint: Endpoint) -> str:
    """local: served on this machine (Ollama, the stub); hosted: anything else. A label for results only."""
    return "local" if urlparse(endpoint.base_url).hostname in ("localhost", "127.0.0.1", "::1") else "hosted"


# ---------------------------------------------------------------- pacing


@dataclass
class Pacer:
    """Per-endpoint state shared by every call in this process: when the last request went out and
    what the endpoint last said about its remaining tokens."""

    last_request: float | None = None
    remaining_tokens: float | None = None
    tokens_reset_at: float | None = None

    def wait_needed(self, endpoint: Endpoint, prompt_tokens: int, now: float) -> tuple[float, str]:
        waits = [(0.0, "")]
        if endpoint.min_request_interval_s and self.last_request is not None:
            waits.append((self.last_request + endpoint.min_request_interval_s - now, "min_request_interval"))
        if (self.remaining_tokens is not None and self.tokens_reset_at is not None
                and prompt_tokens > self.remaining_tokens):
            waits.append((self.tokens_reset_at - now, "tokens_per_minute"))
        wait, reason = max(waits)
        return max(0.0, wait), reason

    def sent(self, now: float) -> None:
        self.last_request = now

    def observe(self, limits: dict[str, float], now: float) -> None:
        if "remaining_tokens" in limits and "reset_tokens_s" in limits:
            self.remaining_tokens = limits["remaining_tokens"]
            self.tokens_reset_at = now + limits["reset_tokens_s"]


_pacers: dict[str, Pacer] = {}


def pacer_for(endpoint: Endpoint) -> Pacer:
    return _pacers.setdefault(f"{endpoint.name}|{endpoint.base_url}|{endpoint.model}", Pacer())


# ---------------------------------------------------------------- retrying


@dataclass
class Waits:
    """How a call waits: the caller's clock, sleep and remaining wall-clock time."""

    remaining_s: Callable[[], float]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    rng: Callable[[], float] = random.random
    on_wait: Callable[[dict], None] = field(default=lambda _: None)


def backoff(retry: int, hints: dict[str, float], rng: Callable[[], float],
            base_s: float = BACKOFF_BASE_S) -> tuple[float, str]:
    """Seconds to wait before retry number `retry` (1-based), and where the number came from."""
    for source in ("retry_after", "retry_delay", "reset_tokens", "reset_requests", "per_minute"):
        if source in hints:
            base = hints[source]
            return base + rng() * min(1.0, 0.1 * base + 0.25), source  # a little jitter on top
    ceiling = min(max(BACKOFF_CAP_S, 2 * base_s), base_s * 2 ** (retry - 1))
    return ceiling * (0.5 + 0.5 * rng()), "backoff"


def check_request_size(endpoint: Endpoint, prompt_tokens: int) -> None:
    """A prompt over the per-minute token limit can never be sent: fail now, don't retry."""
    if endpoint.tokens_per_minute and prompt_tokens > endpoint.tokens_per_minute:
        raise ModelRequestTooLarge(
            f"prompt ~{prompt_tokens} tokens is larger than endpoint {endpoint.name!r}'s limit of "
            f"{endpoint.tokens_per_minute} tokens per minute, so it can never be sent")


def complete_with_retry(client: ModelClient, endpoint: Endpoint, messages: list[Message],
                        tools: list[ToolSpec] | None, *, strict: bool, prompt_tokens: int,
                        waits: Waits) -> Completion:
    check_request_size(endpoint, prompt_tokens)
    pacer = pacer_for(endpoint)
    retry = unavailable = 0
    while True:
        wait, reason = pacer.wait_needed(endpoint, prompt_tokens, waits.clock())
        if wait > 0:
            _wait(waits, wait, {"kind": "pace", "reason": reason, "status": None})
        timeout = min(endpoint.timeout_seconds, max(1.0, waits.remaining_s()))
        pacer.sent(waits.clock())
        try:
            completion = client.complete(messages, tools, strict=strict, timeout_s=timeout)
        except ModelRateLimited as exc:
            retry += 1
            if exc.status == 503:  # unavailable: may count against a daily request quota, so it has its own cap
                unavailable += 1
                limit = endpoint.max_unavailable_retries
                if limit is None:
                    limit = endpoint.max_rate_limit_retries
                if unavailable > limit:
                    raise ModelError(f"HTTP 503 unavailable after {limit} retries", status=503,
                                     category="unavailable") from exc
                wait, source = backoff(unavailable, exc.hints, waits.rng, endpoint.unavailable_backoff_s)
            else:
                if retry - unavailable > endpoint.max_rate_limit_retries:
                    raise ModelError(f"HTTP {exc.status} still rate limited after "
                                     f"{endpoint.max_rate_limit_retries} retries", status=exc.status,
                                     category="rate_limited") from exc
                wait, source = backoff(retry - unavailable, exc.hints, waits.rng)
            _wait(waits, wait, {"kind": "retry", "retry": retry, "status": exc.status, "source": source})
            continue
        pacer.observe(completion.rate_limit, waits.clock())
        return completion


def _wait(waits: Waits, seconds: float, info: dict) -> None:
    remaining = waits.remaining_s()
    if seconds >= remaining:
        raise ModelWaitTooLong(f"rate limit asks for a {seconds:.1f}s wait but only {max(0.0, remaining):.1f}s "
                               "of the run's wall-clock budget is left")
    waits.on_wait({**info, "wait_s": round(seconds, 3)})
    waits.sleep(seconds)
