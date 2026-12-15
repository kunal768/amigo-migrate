"""Per-run budgets: tokens, cost, wall-clock time, and context size."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason  # budget_tokens | budget_cost | budget_wall_clock | budget_context


@dataclass
class Budget:
    max_tokens: int
    max_cost_usd: float
    max_wall_seconds: float
    context_limit_tokens: int  # largest prompt we may send
    max_output_tokens: int
    clock: Callable[[], float] = time.monotonic
    tokens_used: int = 0
    cost_usd: float = 0.0
    started: float = field(default=-1.0)

    def __post_init__(self):
        if self.started < 0:
            self.started = self.clock()

    def elapsed(self) -> float:
        return self.clock() - self.started

    def check_wall_clock(self) -> None:
        if self.elapsed() > self.max_wall_seconds:
            raise BudgetExceeded("budget_wall_clock", f"{self.elapsed():.0f}s > {self.max_wall_seconds:.0f}s")

    def check_before_call(self, prompt_tokens: int, worst_call_cost_usd: float = 0.0) -> None:
        """Refuse a call that could cross a budget, before it is made. `worst_call_cost_usd`: what
        the call would cost at this prompt size and the endpoint's full output limit."""
        self.check_wall_clock()
        if prompt_tokens > self.context_limit_tokens:
            raise BudgetExceeded("budget_context", f"prompt ~{prompt_tokens} tokens > {self.context_limit_tokens}")
        if self.tokens_used + prompt_tokens + self.max_output_tokens > self.max_tokens:
            raise BudgetExceeded("budget_tokens", f"{self.tokens_used} used + next call could exceed {self.max_tokens}")
        if self.cost_usd >= self.max_cost_usd or self.cost_usd + worst_call_cost_usd > self.max_cost_usd:
            raise BudgetExceeded("budget_cost", f"${self.cost_usd:.4f} used + next call could cost "
                                                f"${worst_call_cost_usd:.4f} > ${self.max_cost_usd:.2f}")

    def record(self, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        self.tokens_used += input_tokens + output_tokens
        self.cost_usd += cost_usd
