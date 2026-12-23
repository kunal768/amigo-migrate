"""Model endpoints, defined by admins in configs/models.toml.

Keys are never stored: `api_key_env` names an environment variable that is
read at call time.
"""

import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Prices(BaseModel):
    """USD per million tokens. 0 for local endpoints."""

    model_config = ConfigDict(extra="forbid")
    input: float = 0.0
    cached_input: float = 0.0
    output: float = 0.0


TPM_PROMPT_SHARE = 0.875  # 7,000 of an 8,000 tokens-per-minute limit


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an `api_key = "..."` field is rejected

    name: str = ""
    base_url: str
    model: str
    api_key_env: str = ""  # name of the env var holding the key; "" for no key
    locality: Literal["internal", "external"]
    context_window: int = Field(gt=0)
    max_output_tokens: int = 4096
    timeout_seconds: float = 300.0
    supports_tools: bool = True
    # How the model writes tool calls. "native": OpenAI-format `tool_calls` in the response.
    # "text_json": the model writes {"name": ..., "arguments": ...} as plain text, and the adapter
    # parses it out of the reply; the calls are then validated the same way as native ones.
    tool_call_format: Literal["native", "text_json"] = "native"
    supports_strict_schema: bool = False
    supports_prompt_caching: bool = False
    max_malformed_calls_per_attempt: int = 3
    # Rate limits. tokens_per_minute: the endpoint's per-minute token limit; a single prompt larger than
    # this can never be sent, and the prompt budget stays under ~7/8 of it so compaction happens first.
    # min_request_interval_s: the least time between two requests (pacing for unknown limits).
    # max_rate_limit_retries: 429/503 retries per call; their waits count toward the run's wall clock.
    tokens_per_minute: int | None = Field(default=None, gt=0)
    min_request_interval_s: float = Field(default=0.0, ge=0)
    max_rate_limit_retries: int = Field(default=8, ge=0)
    # HTTP 503 (unavailable) on its own cap and backoff: some free tiers count a 503 against the daily
    # request quota. None: same cap as max_rate_limit_retries.
    max_unavailable_retries: int | None = Field(default=None, ge=0)
    unavailable_backoff_s: float = Field(default=2.0, gt=0)
    prices: Prices = Prices()
    # Sampling, sent only when set (MigrationBench sets both, the same for every model; providers that
    # ignore `seed` still get the temperature).
    temperature: float | None = Field(default=None, ge=0, le=2)
    seed: int | None = None
    accepts_temperature: bool = True  # false: the model refuses one (claude-sonnet-5-6: "deprecated")
    # The stub model server (scripts/stub_model.py), for tests and the demo. Only a
    # stub endpoint can run the sabotage demo; configs/models.toml never has one.
    stub: bool = False

    def sabotage_variant(self) -> "Endpoint":
        """The same stub, on the path where attempt 1 submits planted bug 1."""
        base, _, version = self.base_url.rstrip("/").rpartition("/")
        return self.model_copy(update={"base_url": f"{base}/sabotage/{version}"})

    def prompt_token_limit(self, context_fraction: float) -> int:
        """The largest prompt a run may send: a share of the context window, less the output, and
        under the per-minute token limit with room to spare."""
        limit = int(self.context_window * context_fraction) - self.max_output_tokens
        if self.tokens_per_minute:
            limit = min(limit, int(self.tokens_per_minute * TPM_PROMPT_SHARE))
        return limit

    def api_key(self) -> str | None:
        if not self.api_key_env:
            return None
        key = os.environ.get(self.api_key_env)
        if not key:
            raise RuntimeError(f"endpoint {self.name}: environment variable {self.api_key_env} is not set")
        return key

    def cost_usd(self, input_tokens: int, cached_tokens: int | None, output_tokens: int) -> float:
        cached = cached_tokens or 0
        p = self.prices
        return ((input_tokens - cached) * p.input + cached * p.cached_input + output_tokens * p.output) / 1_000_000


class Budgets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_tokens: int = 400_000
    max_cost_usd: float = 5.0
    max_wall_seconds: float = 1800.0
    context_fraction: float = 0.9  # share of the context window a prompt may use


class ModelsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_endpoint: str
    budgets: Budgets = Budgets()
    endpoints: dict[str, Endpoint]


def load_endpoints(path: str | Path) -> ModelsConfig:
    data = tomllib.loads(Path(path).read_text())
    cfg = ModelsConfig.model_validate(data)
    for name, ep in cfg.endpoints.items():
        ep.name = name
    if cfg.default_endpoint not in cfg.endpoints:
        raise ValueError(f"default_endpoint {cfg.default_endpoint!r} is not defined")
    return cfg
