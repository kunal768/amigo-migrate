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
    supports_strict_schema: bool = False
    supports_prompt_caching: bool = False
    max_malformed_calls_per_attempt: int = 3
    prices: Prices = Prices()
    # The stub model server (scripts/stub_model.py), for tests and the demo. Only a
    # stub endpoint can run the sabotage demo; configs/models.toml never has one.
    stub: bool = False

    def sabotage_variant(self) -> "Endpoint":
        """The same stub, on the path where attempt 1 submits planted bug 1."""
        base, _, version = self.base_url.rstrip("/").rpartition("/")
        return self.model_copy(update={"base_url": f"{base}/sabotage/{version}"})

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
