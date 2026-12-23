"""The orchestrator: drives one run through the state machine.

PENDING -> PLANNING -> SAMPLE_RUN -> SAMPLE_CHECK -> LOADING -> FINAL_CHECK
        -> AWAITING_APPROVAL, going back to PLANNING after a failed check while
attempts remain, and to FAILED on budget, locality or exhausted attempts.
M3 never cuts over: the live schema only changes after approval (M4).
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from amigo import contracts, cutover
from amigo.agent.budget import Budget, BudgetExceeded
from amigo.agent.loop import Agent, AttemptResult
from amigo.checker.config import Config, load_config
from amigo.engine import ddl
from amigo.engine import runner as engine
from amigo.engine.connections import connect_reader
from amigo.engine.transform import TransformError
from amigo.models import Endpoint, ModelClient, load_endpoints
from amigo.models.openai_compat import OpenAICompatibleClient
from amigo.orchestrator import feedback
from amigo.orchestrator.schema import constraint_names, read_schema
from amigo.orchestrator.states import STOPS, InvalidTransition, check_transition
from amigo.orchestrator.store import Store

ClientFactory = Callable[[Endpoint], ModelClient]


class RunRefused(RuntimeError):
    """The run would break a policy (e.g. sensitive columns to an external endpoint)."""


@dataclass
class RunOptions:
    config_path: str = "configs/demo.toml"
    task_path: str = "tasks/demo.md"
    models_path: str = "configs/models.toml"
    endpoint: str | None = None  # default: models.toml's default_endpoint
    policy: feedback.Policy = "masked"
    max_attempts: int = 3
    workers: int = 4
    use_tools: bool | None = None  # None: the endpoint's supports_tools
    started_by: str = "cli"
    dry_run: bool = False  # sample run only (staging); ends in SAMPLE_PASSED, never touches the target
    sabotage: bool = False  # demo: the stub submits planted bug 1 on attempt 1 (stub endpoints only)
    # Evaluation repair tasks: attempt 1 is this SQL (table -> transform) instead of a model call, so
    # the model's first own attempt starts from that submission's real checker feedback.
    first_attempt: dict[str, str] | None = None
    # A migration uses only an approved contract (amigo/contracts.py). Model evaluations (amigo eval) run
    # suites, not contracts: they set this False, and such a run can never be cut over.
    require_approval: bool = True
    # MigrationBench only (amigo/bench/datasets.py): drop this dataset's contract's sensitive tags for
    # an endpoint not marked internal, in memory. Refused for any run `amigo bench` didn't start.
    bench_strip_tags: str | None = None


class Orchestrator:
    def __init__(self, store: Store, client_factory: ClientFactory = OpenAICompatibleClient,
                 clock: Callable[[], float] = time.monotonic):
        self.store, self.client_factory, self.clock = store, client_factory, clock

    # ------------------------------------------------------------------ start

    def start(self, opts: RunOptions) -> str:
        """Create the run (PENDING) after checking it may run at all."""
        models = load_endpoints(opts.models_path)
        endpoint = models.endpoints[opts.endpoint or models.default_endpoint]
        if opts.require_approval:
            try:
                approval, cfg = contracts.require(self.store, opts.config_path, opts.task_path)
            except contracts.NotApproved as exc:
                raise RunRefused(str(exc)) from None
            contract = contracts.snapshot_entry(approval)
        else:
            cfg, contract = load_config(opts.config_path), None
        if opts.policy not in feedback.POLICIES:
            raise RunRefused(f"unknown policy {opts.policy!r}")
        stripped = None
        if opts.bench_strip_tags is not None:
            from amigo.bench import datasets as bench_datasets

            try:
                cfg = bench_datasets.strip_tags(cfg, opts.bench_strip_tags, opts.started_by, endpoint.locality)
            except bench_datasets.StripRefused as exc:
                raise RunRefused(str(exc)) from None
            stripped = {"dataset": opts.bench_strip_tags,
                        "reason": bench_datasets.REASON.format(dataset=opts.bench_strip_tags)}
        tagged = {t.name: sorted(t.sensitive_columns()) for t in cfg.tables if t.sensitive_columns()}
        if tagged and endpoint.locality != "internal":
            raise RunRefused(
                f"tables with sensitive columns {tagged} may only use internal endpoints; "
                f"{endpoint.name} is {endpoint.locality}")
        if opts.sabotage:
            if not endpoint.stub:
                raise RunRefused(f"sabotage needs a stub endpoint; {endpoint.name} is a real model")
            endpoint = endpoint.sabotage_variant()
        run_id = f"mig-{uuid.uuid4().hex[:12]}"
        use_tools = endpoint.supports_tools if opts.use_tools is None else opts.use_tools
        snapshot = {  # everything the run will use; later edits to configs/ or tasks/ don't affect it
            "checker_config": cfg.model_dump(mode="json"),
            "endpoint": endpoint.model_dump(mode="json"),
            "budgets": models.budgets.model_dump(mode="json"),
            "task": Path(opts.task_path).read_text(),
            "contract": contract,  # the approval this run uses; None: an evaluation run, never cut over
        }
        if not opts.require_approval:
            snapshot["evaluation"] = True
        if stripped:
            snapshot["tags_stripped"] = stripped
        if opts.first_attempt is not None:
            if set(opts.first_attempt) != {t.name for t in cfg.tables}:
                raise RunRefused(f"first_attempt must give a transform for every table: {sorted(t.name for t in cfg.tables)}")
            snapshot["first_attempt"] = dict(opts.first_attempt)
        config_hash = snapshot_hash(snapshot)
        self.store.create_run(
            id=run_id, state="PENDING", config_path=str(Path(opts.config_path).resolve()),
            task_path=str(Path(opts.task_path).resolve()), endpoint=endpoint.name, locality=endpoint.locality,
            policy=opts.policy, use_tools=int(use_tools), max_attempts=opts.max_attempts,
            budgets=models.budgets.model_dump() | {"workers": opts.workers},
            started_by=opts.started_by, dry_run=int(opts.dry_run), snapshot=snapshot, config_hash=config_hash,
            sabotage=int(opts.sabotage),
        )
        self._event(run_id, "PENDING", 0, "run_created", {
            "endpoint": endpoint.name, "model": endpoint.model, "locality": endpoint.locality,
            "policy": opts.policy, "use_tools": use_tools, "max_attempts": opts.max_attempts,
            "dry_run": opts.dry_run, "sabotage": opts.sabotage, "config_hash": config_hash,
            "started_by": opts.started_by})
        return run_id

    # ------------------------------------------------------------------ decisions (M4)

    def approve(self, run_id: str, approved_by: str) -> dict:
        """Cut over. If the cutover is refused, nothing changes: still AWAITING_APPROVAL."""
        run = self._require(run_id, "AWAITING_APPROVAL")
        if not run["snapshot"].get("contract"):
            raise InvalidTransition(f"{run_id} was started without an approved contract (an evaluation run, or "
                                    "a run from before contracts were approved); it can't be cut over")
        cutover.cutover(run["load_run_id"], approved_by)  # one transaction; raises before any change
        for new in ("CUTOVER", "DONE"):
            self._transition(run_id, new, {"by": approved_by})
        return self.store.get_run(run_id)

    def reject(self, run_id: str, rejected_by: str, reason: str) -> dict:
        """Mark the verified load rejected and drop app_next (frees the disk)."""
        run = self._require(run_id, "AWAITING_APPROVAL")
        cutover.reject(run["load_run_id"])
        self._transition(run_id, "REJECTED", {"by": rejected_by, "reason": reason})
        return self.store.get_run(run_id)

    def rollback(self, run_id: str, by: str) -> dict:
        run = self._require(run_id, "DONE")
        cutover.rollback(run["load_run_id"])
        self._transition(run_id, "ROLLED_BACK", {"by": by})
        return self.store.get_run(run_id)

    def _require(self, run_id: str, state: str) -> dict:
        run = self.store.get_run(run_id)
        if run["state"] != state:
            raise InvalidTransition(f"run {run_id} is {run['state']}, not {state}")
        return run

    def _transition(self, run_id: str, new: str, payload: dict) -> None:
        run = self.store.get_run(run_id)
        check_transition(run["state"], new)
        self.store.update_run(run_id, state=new)
        self._event(run_id, new, run["attempt"], "state", {"from": run["state"], "to": new, **payload})

    # ------------------------------------------------------------------ drive

    def run(self, run_id: str) -> dict:
        """Drive the run until it fails or waits for approval. Returns the run row."""
        run = self.store.get_run(run_id)
        if not run["snapshot"].get("evaluation"):
            try:  # on resume too: the snapshot must still be the contract it was approved as
                contracts.require_snapshot(self.store, run["snapshot"].get("contract"),
                                           run["snapshot"]["checker_config"], run["snapshot"]["task"])
            except contracts.NotApproved as exc:
                if run["state"] not in STOPS:
                    self._transition(run_id, "FAILED", {"reason": "contract_not_approved", "detail": str(exc)})
                    self.store.update_run(run_id, failure_reason="contract_not_approved", failure_detail=str(exc))
                return self.store.get_run(run_id)
        ctx = self._context(run_id)
        self._restore_history(ctx)
        try:
            self._drive(ctx)
        except BudgetExceeded as exc:
            self._fail(ctx, exc.reason, str(exc))
        finally:
            self.store.update_run(run_id, tokens=ctx.budget.tokens_used, cost_usd=round(ctx.budget.cost_usd, 6),
                                  wall_seconds=round(ctx.budget.elapsed(), 2))
        return self.store.get_run(run_id)

    def _drive(self, ctx: "_Ctx") -> None:
        run = self.store.get_run(ctx.run_id)
        state, attempt = run["state"], run["attempt"]
        if state == "PENDING":
            self._go(ctx, "PLANNING")
            state = "PLANNING"
        findings_text = run.get("last_feedback")
        transforms = run.get("transforms")
        outcome: Orchestrator._Load | None = None  # set by SAMPLE_RUN; None when resuming at SAMPLE_CHECK
        while state not in STOPS:
            ctx.budget.check_wall_clock()
            if state == "PLANNING":
                attempt += 1
                self.store.update_run(ctx.run_id, attempt=attempt)
                text = findings_text or feedback.first_attempt_text(ctx.tables)
                if attempt == 1 and ctx.first_attempt is not None:
                    result = ctx.agent.given(attempt, text, ctx.first_attempt,
                                             feedback.render_given_attempt(ctx.first_attempt, ctx.tables))
                else:
                    result = ctx.agent.attempt(attempt, text)
                payload = self._attempt_payload(ctx, result)
                if attempt == 1 and ctx.first_attempt is not None:
                    payload["given"] = True  # not the model's: an evaluation task's starting point
                self._event(ctx.run_id, "PLANNING", attempt, "attempt_finished", payload)
                if result.failure:
                    if result.failure.startswith("budget_") or result.failure == "quota_exhausted":
                        return self._fail(ctx, result.failure, result.detail)
                    ctx.agent.record_failure([f"agent:{result.failure}"])
                    findings_text = self._retry_text(ctx, attempt, [], f"{result.failure}: {result.detail}")
                    state = self._retry_or_fail(ctx, attempt, "PLANNING", findings_text)
                    continue
                transforms = result.transforms
                self.store.update_run(ctx.run_id, transforms=transforms, load_run_id=None)
                state = self._go(ctx, "SAMPLE_RUN")
            elif state == "SAMPLE_RUN":
                outcome = self._engine_load(ctx, transforms, db="staging", mode="sample")
                state = self._go(ctx, "SAMPLE_CHECK")
            elif state == "SAMPLE_CHECK":
                if outcome is None:  # resumed here: the sample run's result is gone, so run it again
                    outcome = self._engine_load(ctx, transforms, db="staging", mode="sample")
                if outcome.ok:
                    dry = self.store.get_run(ctx.run_id)["dry_run"]
                    state = self._go(ctx, "SAMPLE_PASSED" if dry else "LOADING")
                else:
                    findings_text = self._findings_text(ctx, attempt, outcome.findings)
                    state = self._retry_or_fail(ctx, attempt, "SAMPLE_CHECK", findings_text)
            elif state == "LOADING":
                outcome = self._resume_or_load(ctx, transforms)
                if outcome.ok:
                    state = self._go(ctx, "FINAL_CHECK")
                elif outcome.fatal:
                    return self._fail(ctx, "target_busy", outcome.fatal)
                else:
                    findings_text = self._findings_text(ctx, attempt, outcome.findings)
                    state = self._retry_or_fail(ctx, attempt, "LOADING", findings_text)
            elif state == "FINAL_CHECK":
                load_run_id = self.store.get_run(ctx.run_id)["load_run_id"]
                if _engine_status("target", load_run_id) == "verified":  # resumed after finalize had finished
                    state = self._go(ctx, "AWAITING_APPROVAL")
                    continue
                report = engine.finalize(load_run_id, db="target")
                self._event(ctx.run_id, "FINAL_CHECK", attempt, "final_check", {
                    "passed": report.passed, "checks_passed": report.checks_passed,
                    "checks_total": report.checks_total, "failed": [c.name for c in report.failed()]})
                if report.passed:
                    state = self._go(ctx, "AWAITING_APPROVAL")
                else:
                    findings_text = self._findings_text(ctx, attempt, feedback.findings_from_report(report),
                                                        from_engine=False)
                    state = self._retry_or_fail(ctx, attempt, "FINAL_CHECK", findings_text)

    def _restore_history(self, ctx: "_Ctx") -> None:
        """After a restart, give the agent back the attempts it made before, from the event log.

        Each finished attempt comes back as its summary: the SQL it submitted and the checks that
        failed (or why it produced no usable submission). An attempt that was cut off before it
        finished left nothing to restore; the run starts the next one as before."""
        events = self.store.events(ctx.run_id)
        finished = [e for e in events if e["type"] == "attempt_finished"]
        if not finished:
            return
        failed: dict[int, list[str]] = {}
        for e in events:
            if e["type"] == "checks_failed":
                failed.setdefault(e["attempt"], []).extend(e["payload"]["checks"])
        restored = []
        for e in finished:
            n, payload = e["attempt"], e["payload"]
            checks = sorted(set(failed.get(n, []))) or (
                [f"agent:{payload['failure']}"] if payload.get("failure") else [])
            ctx.agent.restore(n, payload.get("transforms"), checks)
            restored.append({"attempt": n, "failed": checks})
        self._event(ctx.run_id, self.store.get_run(ctx.run_id)["state"], finished[-1]["attempt"],
                    "history_restored", {"attempts": restored})

    # ------------------------------------------------------------------ engine steps

    @dataclass
    class _Load:
        ok: bool
        findings: list[feedback.Finding]
        fatal: str | None = None

    def _engine_sink(self, ctx: "_Ctx", db: str, mode: str):
        """Engine events -> run events: batched chunk updates and engine run states."""
        state = "SAMPLE_RUN" if mode == "sample" else "LOADING"
        attempt = self.store.get_run(ctx.run_id)["attempt"]

        def on_engine_event(event: dict) -> None:
            if event.get("type") == "run" and event.get("status") == "loading":
                # Record the engine run the moment it starts, so the UI can show it live.
                run = self.store.get_run(ctx.run_id)
                if mode == "sample" and event["run_id"] not in run["sample_run_ids"]:
                    self.store.update_run(ctx.run_id, sample_run_ids=[*run["sample_run_ids"], event["run_id"]])
                elif mode == "full":
                    self.store.update_run(ctx.run_id, load_run_id=event["run_id"])
            if event.get("type") == "chunks":  # batched by the engine, ~4 per second at most
                self._event(ctx.run_id, state, attempt, "chunks", {
                    "engine_run_id": event["run_id"], "db": db, "mode": mode, "updates": event["updates"]})
            else:
                self._event(ctx.run_id, state, attempt, "engine_run", event)
        return on_engine_event

    def _engine_load(self, ctx: "_Ctx", transforms: dict, db: str, mode: str) -> "_Load":
        state = "SAMPLE_RUN" if mode == "sample" else "LOADING"
        run = self.store.get_run(ctx.run_id)
        on_engine_event = self._engine_sink(ctx, db, mode)

        try:
            summary = engine.load(ctx.cfg, transforms, db=db, mode=mode, workers=ctx.workers,
                                  on_event=on_engine_event)
        except TransformError as exc:
            return self._Load(False, [feedback.Finding(check="sql_error", sql_error=str(exc))])
        except engine.EngineError as exc:
            return self._Load(False, [], fatal=str(exc))
        if mode == "sample":
            ids = self.store.get_run(ctx.run_id)["sample_run_ids"]  # usually recorded already, at start
            if summary.run_id not in ids:
                self.store.update_run(ctx.run_id, sample_run_ids=[*ids, summary.run_id])
        else:
            self.store.update_run(ctx.run_id, load_run_id=summary.run_id)
        ok = summary.status in ("verified", "loaded")
        self._event(ctx.run_id, state, run["attempt"], "engine_finished",
                    {"engine_run_id": summary.run_id, "status": summary.status, "chunks": summary.chunks})
        return self._Load(ok, [] if ok else self._ledger_findings(db, summary.run_id, ctx.tables))

    def _resume_or_load(self, ctx: "_Ctx", transforms: dict) -> "_Load":
        """LOADING: resume this attempt's interrupted full load, or start one."""
        load_run_id = self.store.get_run(ctx.run_id)["load_run_id"]
        if load_run_id and _engine_status("target", load_run_id) in ("loading", "loaded"):
            self._event(ctx.run_id, "LOADING", self.store.get_run(ctx.run_id)["attempt"], "load_resumed",
                        {"engine_run_id": load_run_id})
            summary = engine.resume(load_run_id, db="target", workers=ctx.workers,
                                    on_event=self._engine_sink(ctx, "target", "full"))
            ok = summary.status in ("loaded", "verified")
            return self._Load(ok, [] if ok else self._ledger_findings("target", load_run_id, ctx.tables))
        return self._engine_load(ctx, transforms, db="target", mode="full")

    def _ledger_findings(self, db: str, engine_run_id: str, tables: list[str]) -> list[feedback.Finding]:
        with connect_reader(db) as conn:
            cur = conn.execute(
                "SELECT table_name, seq, lo, hi, status, error, failure FROM amigo_meta.chunks "
                "WHERE run_id = %s AND status IN ('failed', 'error') ORDER BY table_name, seq", (engine_run_id,))
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        return feedback.findings_from_ledger(rows, tables, first_only=True)

    # ------------------------------------------------------------------ retry / fail

    def _findings_text(self, ctx: "_Ctx", attempt: int, findings: list[feedback.Finding],
                       from_engine: bool = True) -> str:
        """`from_engine`: findings from a fail-fast engine run (first failing chunk only),
        as opposed to a full checker report (FINAL_CHECK)."""
        checks = sorted({f.check for f in findings})
        ctx.agent.record_failure(checks)
        self._event(ctx.run_id, self.store.get_run(ctx.run_id)["state"], attempt, "checks_failed", {"checks": checks})
        return self._retry_text(ctx, attempt, findings, None, first_only=from_engine)

    def _retry_text(self, ctx: "_Ctx", attempt: int, findings: list[feedback.Finding], agent_problem: str | None,
                    first_only: bool = False) -> str:
        if agent_problem:
            return (f"Attempt {attempt} did not produce a usable submission ({agent_problem}).\n"
                    f"Attempt {attempt + 1}. Submit one transform for each table: {', '.join(ctx.tables)}.")
        return feedback.render_feedback(findings, ctx.exposure, attempt + 1, ctx.tables,
                                        first_failure_only=first_only,
                                        transforms=self.store.get_run(ctx.run_id)["transforms"])

    def _retry_or_fail(self, ctx: "_Ctx", attempt: int, state: str, text: str) -> str:
        run = self.store.get_run(ctx.run_id)
        if attempt >= run["max_attempts"]:
            self._fail(ctx, "attempts_exhausted", f"{attempt} attempts failed")
            return "FAILED"
        self.store.update_run(ctx.run_id, last_feedback=text)
        return self._go(ctx, "PLANNING") if state != "PLANNING" else "PLANNING"

    def _fail(self, ctx: "_Ctx", reason: str, detail: str) -> None:
        reason, detail = self._actionable(ctx, reason, detail)
        self.store.update_run(ctx.run_id, failure_reason=reason, failure_detail=detail)
        self._go(ctx, "FAILED", {"reason": reason, "detail": detail})

    def _actionable(self, ctx: "_Ctx", reason: str, detail: str) -> tuple[str, str]:
        """Name the likely fix when the failure has one clear cause."""
        malformed = self.store.events(ctx.run_id, "malformed_call")
        if malformed and all(e["payload"].get("kind") == "tool_call_as_text" for e in malformed):
            endpoint = self.store.get_run(ctx.run_id)["endpoint"]
            return "tool_calls_as_text", (
                f"every malformed call in this run ({len(malformed)}) was a tool call written as plain text: "
                f"the model behind endpoint {endpoint!r} does not emit OpenAI-format tool calls. "
                f"Set tool_call_format = \"text_json\" for {endpoint!r} in configs/models.toml to parse those "
                f"calls, or set supports_tools = false (fenced-SQL mode), or run with --no-tools. "
                f"(Originally: {reason}: {detail})")
        return reason, detail

    def _go(self, ctx: "_Ctx", new: str, payload: dict | None = None) -> str:
        run = self.store.get_run(ctx.run_id)
        check_transition(run["state"], new)
        self.store.update_run(ctx.run_id, state=new)
        self._event(ctx.run_id, new, run["attempt"], "state", {"from": run["state"], "to": new, **(payload or {})})
        return new

    def _event(self, run_id: str, state: str, attempt: int, type_: str, payload: dict) -> None:
        self.store.add_event(run_id, state, attempt, type_, payload)

    def _attempt_payload(self, ctx: "_Ctx", r: AttemptResult) -> dict:
        calls = [e["payload"] for e in self.store.events(ctx.run_id, "model_call") if e["attempt"] == r.number]
        return {
            "ok": r.failure is None, "failure": r.failure, "detail": r.detail, "malformed_calls": r.malformed,
            "model_calls": len(calls),
            "input_tokens": sum(c["input_tokens"] for c in calls),
            "output_tokens": sum(c["output_tokens"] for c in calls),
            "cached_tokens": sum(c["cached_tokens"] or 0 for c in calls),
            "latency_s": round(sum(c["latency_s"] for c in calls), 3),
            "cost_usd": round(sum(c["cost_usd"] for c in calls), 6),
            "tables": sorted(r.transforms or {}),
            "transforms": r.transforms,  # the model's SQL for this attempt (no data), for the UI's tabs and diff
        }

    # ------------------------------------------------------------------ context

    def _context(self, run_id: str) -> "_Ctx":
        run = self.store.get_run(run_id)
        snap = run["snapshot"]  # never the files: admin edits apply to later runs only
        cfg = Config.model_validate(snap["checker_config"])
        endpoint = Endpoint.model_validate(snap["endpoint"])
        budgets = snap["budgets"] | {"workers": run["budgets"].get("workers", 4)}
        budget = Budget(
            max_tokens=budgets["max_tokens"], max_cost_usd=budgets["max_cost_usd"],
            max_wall_seconds=budgets["max_wall_seconds"],
            context_limit_tokens=endpoint.prompt_token_limit(budgets["context_fraction"]),
            max_output_tokens=endpoint.max_output_tokens, clock=self.clock,
        )
        tables = [t.name for t in cfg.tables]
        schemas = load_schemas(cfg)
        exposure = feedback.Exposure(run["policy"], cfg, feedback.Masker(),
                                     identifiers=feedback.catalog_names(schemas, constraints=load_constraint_names(cfg)))
        agent = Agent(
            self.client_factory(endpoint), endpoint, tables,
            read_schema=lambda side: feedback.untrusted(f"{side} schema", schemas[side]),
            summarize=feedback.render_summary, budget=budget,
            on_event=lambda type_, payload: self._event(run_id, self.store.get_run(run_id)["state"],
                                                        payload.get("attempt", 0), type_, payload),
            use_tools=bool(run["use_tools"]),
            python_tables=[t.name for t in cfg.tables if "python" in t.transform_languages],
        )
        agent.start(feedback.render_prefix(snap["task"], schemas["source"], schemas["target"]))
        return _Ctx(run_id, cfg, tables, agent, budget, exposure, budgets.get("workers", 4), snap.get("first_attempt"))


@dataclass
class _Ctx:
    run_id: str
    cfg: Config
    tables: list[str]
    agent: Agent
    budget: Budget
    exposure: feedback.Exposure
    workers: int
    first_attempt: dict[str, str] | None = None


def snapshot_hash(snapshot: dict) -> str:
    import hashlib
    import json

    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _engine_status(db: str, engine_run_id: str | None) -> str | None:
    if not engine_run_id:
        return None
    with connect_reader(db) as conn:
        row = conn.execute("SELECT status FROM amigo_meta.runs WHERE run_id = %s", (engine_run_id,)).fetchone()
    return row[0] if row else None


def _ddl_files(cfg: Config) -> dict:
    return {"schema_file": cfg.target_ddl.schema_file, "indexes_file": cfg.target_ddl.indexes_file,
            "constraints_file": cfg.target_ddl.constraints_file}


def _live_has_tables(tgt, cfg: Config) -> bool:
    return tgt.execute("SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = %s)", (cfg.live_schema,)).fetchone()[0]


def load_constraint_names(cfg: Config) -> frozenset[str]:
    """The target's constraint names (the same on the live schema and the run's shadow schema). An empty
    target has no live schema yet: they come from the approved DDL, built in a rolled-back scratch schema."""
    with connect_reader("target") as tgt:
        if _live_has_tables(tgt, cfg):
            return constraint_names(tgt, cfg.live_schema)
    return ddl.in_scratch_schema(_ddl_files(cfg), constraint_names)


def load_schemas(cfg: Config) -> dict:
    """Both sides' structure, read through read-only access. Stable across attempts and runs.

    The source comes from its connector: for Postgres, the schema the config's tables come from (one,
    for now); for MongoDB, the landing tables and the fields seen in a sample of documents (names and
    types only). The target is read from the live schema but shown as the run's shadow schema
    (`target_schema`), the one the transforms write into, with every name qualified."""
    from amigo.connectors import open_source

    with open_source(cfg) as src, connect_reader("target") as tgt:
        source = src.describe(cfg)
        if _live_has_tables(tgt, cfg):
            return {"source": source, "target": read_schema(tgt, cfg.live_schema, present_as=cfg.target_schema)}
    # An empty target (first migration): the structure the run will build, from the approved DDL.
    return {"source": source, "target": ddl.in_scratch_schema(
        _ddl_files(cfg), lambda conn, schema: read_schema(conn, schema, present_as=cfg.target_schema))}
