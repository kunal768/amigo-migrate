"""The evaluation suite: how well one model endpoint writes transforms, measured on tasks with known answers.

A suite (evals/<name>.toml) lists tasks. Each task is a dry run of a migration: the agent writes the
transforms, the engine loads a sample into staging and the checker judges it. The checker config is
the known answer, and the planted bugs in tests/ show that it catches the mistakes that matter. A
repair task starts from a given wrong submission (one of the planted bugs), so the model's first own
attempt reads the checker's findings on it.

Every run is a dry run: staging only, the target is never touched. Results are kept in the state
database and can be written to a file in the amigo-eval/1 format (docs/evaluation.md).
"""

from __future__ import annotations

import hashlib
import json
import tomllib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from amigo import __version__
from amigo.models import Endpoint, load_endpoints
from amigo.models.ratelimit import provider_of

FORMAT = "amigo-eval/1"
Mode = Literal["tools", "fenced"]

# Typical use per model attempt on the demo suite, from the published runs (docs/evaluation.md), and the
# attempts a run usually takes. Only for the cost estimate shown before a priced run; each run is still
# held to the cost budget in configs/models.toml.
TYPICAL_INPUT_TOKENS = 8_000
TYPICAL_OUTPUT_TOKENS = 3_000
TYPICAL_ATTEMPTS = 1.5


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    description: str
    covers: list[str] = []  # the hard cases this task exercises, for the docs and the results page
    config: str | None = None  # checker config; default: the suite's
    task: str | None = None  # task description; default: the suite's
    start_from: dict[str, str] | None = None  # repair task: table -> SQL file submitted as attempt 1


class SuiteHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: str
    config: str
    task: str
    max_attempts: int = 3  # the model's own attempts per run (a repair task's given attempt not counted)


class Suite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suite: SuiteHeader
    tasks: list[Task]
    root: Path = Field(default=Path("."), exclude=True)

    def path(self, relative: str) -> Path:
        p = Path(relative)
        return p if p.is_absolute() else self.root / p

    def config_of(self, task: Task) -> Path:
        return self.path(task.config or self.suite.config)

    def task_of(self, task: Task) -> Path:
        return self.path(task.task or self.suite.task)

    def start_from(self, task: Task) -> dict[str, str] | None:
        if task.start_from is None:
            return None
        return {table: self.path(f).read_text() for table, f in task.start_from.items()}

    def fingerprint(self) -> str:
        """sha256 over the suite and every file it uses: results with the same fingerprint are comparable."""
        h = hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True).encode())
        files = sorted({str(self.config_of(t)) for t in self.tasks} | {str(self.task_of(t)) for t in self.tasks}
                       | {str(self.path(f)) for t in self.tasks for f in (t.start_from or {}).values()})
        for f in files:
            h.update(f.encode() if not Path(f).is_file() else Path(f).read_bytes())
        return h.hexdigest()


def load_suite(path: Path, root: Path) -> Suite:
    """Paths in the suite are relative to the project root (`root`)."""
    suite = Suite.model_validate({**tomllib.loads(path.read_text()), "root": root})
    names = [t.name for t in suite.tasks]
    if len(set(names)) != len(names):
        raise ValueError(f"{path}: task names must be unique")
    for t in suite.tasks:
        for f in [suite.config_of(t), suite.task_of(t), *(suite.path(x) for x in (t.start_from or {}).values())]:
            if not f.is_file():
                raise ValueError(f"{path}: task {t.name}: no file {f}")
    return suite


# ---------------------------------------------------------------- planning and cost


@dataclass
class Plan:
    suite: Suite
    tasks: list[Task]
    endpoint: Endpoint
    mode: Mode
    repeat: int

    @property
    def runs(self) -> int:
        return len(self.tasks) * self.repeat


def priced(endpoint: Endpoint) -> bool:
    return bool(endpoint.prices.input or endpoint.prices.output)


@dataclass
class CostEstimate:
    expected_usd: float  # typical token use at the endpoint's prices
    at_most_usd: float  # every run spending its whole cost budget


def estimate_cost(plan: Plan, max_cost_per_run: float) -> CostEstimate:
    p = plan.endpoint.prices
    per_attempt = (TYPICAL_INPUT_TOKENS * p.input + TYPICAL_OUTPUT_TOKENS * p.output) / 1_000_000
    return CostEstimate(round(plan.runs * TYPICAL_ATTEMPTS * per_attempt, 4), round(plan.runs * max_cost_per_run, 2))


def make_plan(suite: Suite, models_path: str, endpoint: str | None, mode: Mode | None,
              tasks: list[str] | None, repeat: int) -> Plan:
    models = load_endpoints(models_path)
    name = endpoint or models.default_endpoint
    if name not in models.endpoints:
        raise ValueError(f"no endpoint {name!r} in {models_path}")
    ep = models.endpoints[name]
    chosen = suite.tasks
    if tasks:
        unknown = sorted(set(tasks) - {t.name for t in suite.tasks})
        if unknown:
            raise ValueError(f"no task {', '.join(unknown)} in suite {suite.suite.name}")
        chosen = [t for t in suite.tasks if t.name in tasks]
    if repeat < 1:
        raise ValueError("--repeat must be at least 1")
    return Plan(suite, chosen, ep, mode or ("tools" if ep.supports_tools else "fenced"), repeat)


# ---------------------------------------------------------------- results


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def run_record(run: dict, events: list[dict], index: int, given_first: bool) -> dict:
    """One run's line in the results: what happened, from the run row and its events."""
    finished = [e for e in events if e["type"] == "attempt_finished"]
    own = [e for e in finished if not e["payload"].get("given")]
    failed_by_attempt: dict[int, list[str]] = {}
    for e in events:
        if e["type"] == "checks_failed":
            failed_by_attempt.setdefault(e["attempt"], []).extend(e["payload"]["checks"])
    calls = [e["payload"] for e in events if e["type"] == "model_call"]
    failures = [e["payload"]["failure"] for e in own if e["payload"].get("failure")]
    if run["state"] == "SAMPLE_PASSED":
        outcome = "passed"
    elif run["failure_reason"] == "quota_exhausted" or (own and len(failures) == len(own)
                                                         and set(failures) <= {"model_error", "quota_exhausted"}):
        outcome = "unavailable"  # the endpoint never answered usefully: not counted for or against the model
    else:
        outcome = "failed"
    return {
        "index": index,
        "run_id": run["id"],
        "outcome": outcome,
        "attempts": len(own),
        "attempt_results": [
            {"attempt": e["attempt"], "failure": e["payload"].get("failure"),
             "failed_checks": sorted(set(failed_by_attempt.get(e["attempt"], [])))} for e in own],
        "malformed_calls": sum(e["payload"].get("malformed_calls", 0) for e in own),
        "model_calls": len(calls),
        "tokens": {"input": sum(c["input_tokens"] for c in calls), "output": sum(c["output_tokens"] for c in calls)},
        "cost_usd": round(sum(c["cost_usd"] for c in calls), 6),
        "wall_seconds": round(run["wall_seconds"] or 0, 1),
        "failure_reason": run["failure_reason"],
        "given_first_attempt": given_first,
    }


def summarize(runs: list[dict]) -> dict:
    counted = [r for r in runs if r["outcome"] != "unavailable"]
    passed = [r for r in counted if r["outcome"] == "passed"]
    n = len(counted)
    return {
        "runs": len(runs),
        "counted": n,
        "passed": len(passed),
        "pass_rate": round(len(passed) / n, 4) if n else None,
        "first_attempt_passes": sum(1 for r in passed if r["attempts"] == 1),
        "mean_attempts_when_passed": round(sum(r["attempts"] for r in passed) / len(passed), 2) if passed else None,
        "tokens": {"input": sum(r["tokens"]["input"] for r in runs), "output": sum(r["tokens"]["output"] for r in runs)},
        "cost_usd": round(sum(r["cost_usd"] for r in runs), 6),
        "cost_per_pass_usd": round(sum(r["cost_usd"] for r in runs) / len(passed), 6) if passed else None,
        "wall_seconds": round(sum(r["wall_seconds"] for r in runs), 1),
        "unavailable": len(runs) - n,
    }


@dataclass
class Evaluation:
    """Builds the amigo-eval/1 result as runs finish."""

    id: str
    plan: Plan
    started_by: str
    started_at: str = field(default_factory=_now)
    tasks: dict[str, list[dict]] = field(default_factory=dict)

    def add(self, task: Task, record: dict) -> None:
        self.tasks.setdefault(task.name, []).append(record)

    def result(self, finished: bool) -> dict[str, Any]:
        ep, suite = self.plan.endpoint, self.plan.suite
        all_runs = [r for runs in self.tasks.values() for r in runs]
        return {
            "format": FORMAT,
            "id": self.id,
            "amigo_version": __version__,
            "suite": {"name": suite.suite.name, "fingerprint": suite.fingerprint(),
                      "max_attempts": suite.suite.max_attempts},
            "endpoint": {"name": ep.name, "model": ep.model, "provider": provider_of(ep), "locality": ep.locality,
                         "prices_usd_per_million_tokens": ep.prices.model_dump()},
            "mode": self.plan.mode,
            "repeat": self.plan.repeat,
            "started_by": self.started_by,
            "started_at": self.started_at,
            "finished_at": _now() if finished else None,
            "complete": finished and len(all_runs) == self.plan.runs,
            "summary": summarize(all_runs),
            "tasks": [
                {"name": t.name, "description": t.description, "covers": t.covers,
                 "kind": "repair" if t.start_from else "write",
                 "summary": summarize(self.tasks.get(t.name, [])), "runs": self.tasks.get(t.name, [])}
                for t in self.plan.tasks],
        }


def new_id() -> str:
    return f"eval-{uuid.uuid4().hex[:12]}"
