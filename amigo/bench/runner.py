"""Run MigrationBench for one model endpoint: one dataset, one track, n runs, one result file.

Every run is graded the same way: the run's final transforms are loaded in full into staging by the
chunk engine and checked against the dataset's hidden reference contract (FINAL_CHECK), then the load
is rejected so the next run starts clean. The model never sees the reference: in the transform track the
checker uses it and the agent gets the schemas and task.md; in the e2e track the drafter gets the
schemas, the profile and task.md as its goal, and the transform agent gets the drafted task.

A transform run is an ordinary dry run through the orchestrator (amigo/orchestrator/runner.py) with the
bench's fixed attempt budget, token budget and sampling. On an endpoint not marked internal the run's
contract has its sensitive tags dropped, in memory (amigo/bench/datasets.py, CLAUDE.md); the result
file says so.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import tomlkit

from amigo import __version__
from amigo.bench import (
    BUDGETS,
    DRAFT_MAX_COST_USD,
    FORMAT,
    MAX_ATTEMPTS,
    TEMPERATURE,
    Dataset,
    compare,
    failure_kinds,
    summarize,
)
from amigo.bench.datasets import REASON
from amigo.checker.config import load_config
from amigo.engine import runner as engine
from amigo.evaluation import run_record
from amigo.models import Endpoint, load_endpoints
from amigo.models.openai_compat import OpenAICompatibleClient
from amigo.models.ratelimit import kind_of, provider_of
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.store import Store

ClientFactory = Callable[[Endpoint], object]


def endpoint_kind(ep: Endpoint) -> str:
    """local: served on this machine (Ollama, the stub); hosted: anything else."""
    return kind_of(ep)


def seeded(ep: Endpoint, seed: int) -> Endpoint:
    """The bench's sampling: TEMPERATURE where the model accepts one (else its own default), seed = run."""
    return ep.model_copy(update={"temperature": TEMPERATURE if ep.accepts_temperature else None, "seed": seed})


def write_models(ep: Endpoint, folder: Path) -> Path:
    """A models file with only this endpoint and the bench's budgets: every model runs under the same ones.
    It names the key's environment variable, never the key."""
    doc = tomlkit.document()
    doc["default_endpoint"] = ep.name
    doc["budgets"] = dict(BUDGETS)
    endpoint = {k: v for k, v in ep.model_dump(mode="json", exclude={"name"}).items() if v is not None}
    doc["endpoints"] = {ep.name: endpoint}
    path = folder / f"models-{ep.seed}.toml"
    path.write_text(tomlkit.dumps(doc))
    return path


def source_query() -> Callable[[str], tuple | None]:
    """One read-only query on the source (amigo_reader, a short statement timeout), for the comparison."""
    from amigo.engine.connections import connect_source

    def query(sql: str) -> tuple | None:
        with connect_source() as conn:
            conn.autocommit = True
            conn.execute("SET statement_timeout = '20s'")
            return conn.execute(sql, prepare=True).fetchone()  # one statement only (extended protocol)

    return query


def grade(reference: Path, transforms: dict[str, str]) -> dict:
    """Load the transforms in full into staging and run the reference's final check; then free staging."""
    from amigo.cutover import reject
    from amigo.engine.runner import EngineError, finalize, load

    cfg = load_config(reference)
    missing = sorted({t.name for t in cfg.tables} - set(transforms))
    if missing:
        return {"passed": False, "failed_checks": [], "failure": "missing_table", "detail": f"no transform for {', '.join(missing)}"}
    try:
        summary = load(reference, {t.name: transforms[t.name] for t in cfg.tables}, db="staging", mode="full")
    except EngineError as exc:
        return {"passed": False, "failed_checks": [], "failure": "engine_error", "detail": str(exc)[:300]}
    if summary.status != "loaded":
        problems = [p.table for p in summary.problems]
        return {"passed": False, "failed_checks": [], "failure": "sql_error", "detail": f"load {summary.status}: {problems}"}
    report = finalize(summary.run_id, db="staging")
    reject(summary.run_id, db="staging")
    failed = [c.name for c in report.failed()]
    return {"passed": report.passed, "failed_checks": failed, "failure": None if report.passed else "checks",
            "checks_passed": report.checks_passed, "checks_total": report.checks_total}


class Bench:
    def __init__(self, store: Store, models_path: str, client_factory: ClientFactory = OpenAICompatibleClient,
                 query: Callable[[str], tuple | None] | None = None):
        self.store, self.models_path, self.client_factory = store, models_path, client_factory
        self.query = query

    def run(self, dataset: Dataset, track: str, endpoint: str, runs: int, out: Path,
            on_run: Callable[[int, dict], None] | None = None) -> tuple[Path, dict]:
        models = load_endpoints(self.models_path)
        if endpoint not in models.endpoints:
            raise ValueError(f"no endpoint {endpoint!r} in {self.models_path}")
        ep = models.endpoints[endpoint]
        bench_id = f"bench-{uuid.uuid4().hex[:12]}"
        started = datetime.now(UTC)
        strip = dataset.name if ep.locality != "internal" else None
        records = []
        with tempfile.TemporaryDirectory(prefix="amigo-bench-") as tmp:
            for index in range(1, runs + 1):
                run_ep = seeded(ep, index)
                models_file = write_models(run_ep, Path(tmp))
                record = (self._transform(dataset, run_ep, models_file, bench_id, index, strip) if track == "transform"
                          else self._e2e(dataset, run_ep, models_file, bench_id, index, strip, Path(tmp)))
                records.append(record)
                if on_run:
                    on_run(index, record)
        result = {
            "format": FORMAT, "id": bench_id, "amigo_version": __version__,
            "date": started.isoformat(timespec="seconds"), "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "dataset": {"name": dataset.name, "fingerprint": dataset.fingerprint(), "source": dataset.source[0],
                        # demo-planted is generated at this scale (bench/datasets/demo-planted); the others are fixed
                        "seed_scale": os.environ.get("AMIGO_SEED_SCALE", "1") if dataset.name == "demo-planted" else None},
            "track": track,
            "endpoint": {"name": ep.name, "model": ep.model, "provider": provider_of(ep), "locality": ep.locality,
                         "kind": endpoint_kind(ep), "mode": "tools" if ep.supports_tools else "fenced",
                         "context_window": ep.context_window, "max_output_tokens": ep.max_output_tokens,
                         "prices_usd_per_million_tokens": ep.prices.model_dump()},
            "settings": {"max_attempts": MAX_ATTEMPTS, "temperature": TEMPERATURE if ep.accepts_temperature else None,
                         "seeds": list(range(1, runs + 1)),
                         "budgets": BUDGETS, "draft_max_cost_usd": DRAFT_MAX_COST_USD, "policy": "masked"},
            "prompts": prompt_hashes(dataset.source[0], ep.supports_tools),
            "tags_stripped": bool(strip),
            "tags_stripped_reason": REASON.format(dataset=dataset.name) if strip else None,
            "summary": summarize(records),
            "runs": records,
        }
        folder = out / dataset.name / track
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{ep.name}-{started.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(result, indent=1) + "\n")
        return path, result

    # ------------------------------------------------------------------ the two tracks

    def _transform(self, dataset: Dataset, ep: Endpoint, models_file: Path, bench_id: str, index: int,
                   strip: str | None, config: Path | None = None, task: Path | None = None) -> dict:
        """One transform run: the agent writes transforms for `config` (default: the reference), graded
        by the reference."""
        started = time.monotonic()
        orch = Orchestrator(self.store, client_factory=self.client_factory)
        opts = RunOptions(config_path=str(config or dataset.reference), task_path=str(task or dataset.task),
                          models_path=str(models_file), endpoint=ep.name, dry_run=True,
                          started_by=f"bench:{bench_id}", max_attempts=MAX_ATTEMPTS, require_approval=False,
                          bench_strip_tags=strip)
        try:
            run_id = orch.start(opts)
        except RunRefused as exc:
            return _refused(index, ep.seed, str(exc), time.monotonic() - started)
        try:
            run = orch.run(run_id)
        except psycopg.Error as exc:
            # The contract's own SQL doesn't run on the source (a draft can pass validation with an expression
            # Postgres rejects): the run fails, and its unfinished sample load is released for the next run.
            for engine_run in self.store.get_run(run_id)["sample_run_ids"]:
                try:
                    engine.abandon(engine_run, db="staging")
                except engine.EngineError:
                    pass  # it finished or was never started
            used = run_record(self.store.get_run(run_id), self.store.events(run_id), index, given_first=False)
            return {"index": index, "seed": ep.seed, "run_id": run_id, "outcome": "failed",
                    "attempts": used["attempts"], "tokens": used["tokens"], "cost_usd": used["cost_usd"],
                    "failure_kinds": ["draft_sql_error" if config else "contract_sql_error"], "failed_checks": [],
                    "grade": None, "error": str(exc).splitlines()[0][:300],
                    "wall_seconds": round(time.monotonic() - started, 1)}
        events = self.store.events(run_id)
        rec = run_record(run, events, index, given_first=False)
        own_failed = rec["attempt_results"][-1]["failed_checks"] if rec["attempt_results"] else []
        record = {"index": index, "seed": ep.seed, "run_id": run_id, "outcome": rec["outcome"],
                  "attempts": rec["attempts"], "attempt_results": rec["attempt_results"],
                  "malformed_calls": rec["malformed_calls"], "model_calls": rec["model_calls"],
                  "tokens": rec["tokens"], "cost_usd": rec["cost_usd"], "failure_reason": rec["failure_reason"]}
        if run["state"] == "SAMPLE_PASSED":
            final = _final_transforms(events)
            graded = grade(dataset.reference, final)
            record["grade"] = graded
            record["outcome"] = "passed" if graded["passed"] else "failed"
            record["failure_kinds"] = [] if graded["passed"] else failure_kinds(graded["failed_checks"], graded["failure"])
            record["failed_checks"] = graded["failed_checks"]
        else:
            last = rec["attempt_results"][-1]["failure"] if rec["attempt_results"] else None
            record["grade"] = None
            record["failure_kinds"] = [] if rec["outcome"] == "passed" else failure_kinds(own_failed, last or rec["failure_reason"])
            record["failed_checks"] = own_failed
        record["wall_seconds"] = round(time.monotonic() - started, 1)
        return record

    def _e2e(self, dataset: Dataset, ep: Endpoint, models_file: Path, bench_id: str, index: int,
             strip: str | None, tmp: Path) -> dict:
        """Draft the contract from the goal, compare it with the reference, then a transform run on it."""
        from amigo import drafts
        from amigo.drafter import DraftError, draft
        from amigo.models import ModelError
        from amigo.profile import ProfileSource

        started = time.monotonic()
        kind, where = dataset.source
        source = ProfileSource("mongodb", database=where) if kind == "mongodb" else ProfileSource("postgres", schemas=[where])
        configs, tasks = tmp / f"run-{index}" / "configs", tmp / f"run-{index}" / "tasks"
        configs.mkdir(parents=True)
        tasks.mkdir(parents=True)
        goal = dataset.task.read_text()
        inputs = drafts.gather(goal, source, dataset.live_schema(),
                               drafts.relative_ddl(drafts.ddl_from_folder(dataset.ddl), configs), set(), False)
        try:
            drafted = draft(inputs, self.client_factory(ep), ep, max_cost_usd=DRAFT_MAX_COST_USD)
        except DraftError as exc:
            usage = exc.usage or {}
            # Over the endpoint's tokens per minute: a limit of the provider's tier, not of the model, so the
            # run counts for neither side. Too large for the context window, over budget or invalid: failed.
            # Too large for the context window: not run, and counted for neither side (NOT_RUN says why).
            outcome = {"rate_limit": "unavailable", "too_large": "not_run"}.get(exc.kind, "failed")
            return {"index": index, "seed": ep.seed, "run_id": None, "outcome": outcome, "attempts": 0,
                    "draft": {"valid": False, "refused": None if exc.kind == "invalid" else str(exc),
                              "errors": exc.errors[:20] or [str(exc)[:300]], "usage": usage},
                    "tokens": {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0)},
                    "cost_usd": usage.get("cost_usd", 0.0), "failure_kinds": [DRAFT_KINDS[exc.kind]],
                    "failed_checks": [], "grade": None, "wall_seconds": round(time.monotonic() - started, 1)}
        except ModelError as exc:
            # A model too slow to answer within the timeout failed; an endpoint that didn't answer for any
            # other reason (quota, outage) is counted for neither side, like a transform run.
            timed_out = "Timeout" in str(exc)
            return {"index": index, "seed": ep.seed, "run_id": None,
                    "outcome": "failed" if timed_out else "unavailable", "attempts": 0,
                    "draft": {"valid": False, "errors": [str(exc)[:200]], "usage": {}},
                    "tokens": {"input": 0, "output": 0}, "cost_usd": 0.0,
                    "failure_kinds": ["timeout" if timed_out else "model_error"],
                    "failed_checks": [], "grade": None, "wall_seconds": round(time.monotonic() - started, 1)}
        config_path, task_path = drafts.write(drafted, "bench", configs, tasks, drafts.header("(the dataset's task.md)", ep, drafted))
        draft_cfg = load_config(config_path)
        closeness = compare.compare(draft_cfg, load_config(dataset.reference), self.query if kind == "postgres" else None)
        usage = drafted.usage
        record = self._transform(dataset, ep, models_file, bench_id, index, strip, config=config_path, task=task_path)
        record["draft"] = {"valid": True, "attempts": drafted.attempts, "usage": usage, "compare": closeness,
                           "open_questions": len(drafted.open_questions),
                           "config": Path(config_path).read_text(), "task": Path(task_path).read_text()}
        record["tokens"] = {"input": record["tokens"]["input"] + usage.get("input_tokens", 0),
                            "output": record["tokens"]["output"] + usage.get("output_tokens", 0)}
        record["cost_usd"] = round(record["cost_usd"] + usage.get("cost_usd", 0.0), 6)
        record["wall_seconds"] = round(time.monotonic() - started, 1)
        return record


def _final_transforms(events: list[dict]) -> dict[str, str]:
    """The transforms of the attempt that passed the sample (the last finished attempt)."""
    for e in reversed(events):
        if e["type"] == "attempt_finished" and e["payload"].get("transforms"):
            return e["payload"]["transforms"]
    return {}


DRAFT_KINDS = {"invalid": "draft_invalid", "too_large": "draft_too_large", "rate_limit": "rate_limit",
               "budget": "budget"}


def prompt_hashes(source_kind: str, use_tools: bool) -> dict:
    """SHA-256 of the fixed instructions every model gets on a dataset: the drafter's system prompt for the
    source kind, and the transform agent's system prompt with its tool definitions (the table list, which
    comes from the contract, left out). The rest of each prompt (task, schemas, profile) comes from the
    dataset, which the result file pins by its fingerprint."""
    from amigo.agent.loop import system_prompt
    from amigo.agent.tools import tool_specs
    from amigo.orchestrator import feedback

    draft = feedback.render_draft_prompt("", {"documents": {}} if source_kind == "mongodb" else {}, None, {},
                                         internal=True)[0][1]
    tools = [vars(t) for t in tool_specs(["<table>"])] if use_tools else []
    transform = system_prompt(use_tools) + "\n" + json.dumps(tools, sort_keys=True)
    return {"draft_sha256": hashlib.sha256(draft.encode()).hexdigest(),
            "transform_sha256": hashlib.sha256(transform.encode()).hexdigest(),
            "transform_mode": "tools" if use_tools else "fenced"}


def _refused(index: int, seed: int | None, why: str, seconds: float) -> dict:
    return {"index": index, "seed": seed, "run_id": None, "outcome": "failed", "attempts": 0, "refused": why,
            "tokens": {"input": 0, "output": 0}, "cost_usd": 0.0, "failure_kinds": ["refused"], "failed_checks": [],
            "grade": None, "wall_seconds": round(seconds, 1)}

