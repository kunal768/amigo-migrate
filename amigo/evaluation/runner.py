"""Run an evaluation plan: one dry run per task and repetition, one after another."""

from __future__ import annotations

from collections.abc import Callable

from amigo.evaluation import Evaluation, Plan, new_id, run_record
from amigo.orchestrator.runner import Orchestrator, RunOptions
from amigo.orchestrator.store import Store


def run_plan(plan: Plan, orch: Orchestrator, store: Store, models_path: str, started_by: str,
             on_run: Callable[[str, int, dict], None] | None = None) -> dict:
    """Run every task `plan.repeat` times as dry runs (staging only) and return the amigo-eval/1 result.

    The evaluation row in the state database is updated after each run, so an interrupted evaluation
    keeps what it measured (state INTERRUPTED, `complete` false)."""
    ev = Evaluation(new_id(), plan, started_by)
    store.create_evaluation(id=ev.id, state="RUNNING", suite=plan.suite.suite.name, endpoint=plan.endpoint.name,
                            model=plan.endpoint.model, mode=plan.mode, started_by=started_by,
                            result=ev.result(finished=False))
    try:
        for task in plan.tasks:
            start_from = plan.suite.start_from(task)
            for index in range(1, plan.repeat + 1):
                run_id = orch.start(RunOptions(
                    config_path=str(plan.suite.config_of(task)), task_path=str(plan.suite.task_of(task)),
                    models_path=models_path, endpoint=plan.endpoint.name, use_tools=plan.mode == "tools",
                    dry_run=True, started_by=f"eval:{ev.id}", first_attempt=start_from,
                    max_attempts=plan.suite.suite.max_attempts + (1 if start_from else 0), require_approval=False))
                run = orch.run(run_id)
                record = run_record(run, store.events(run_id), index, given_first=start_from is not None)
                ev.add(task, record)
                store.update_evaluation(ev.id, result=ev.result(finished=False))
                if on_run:
                    on_run(task.name, index, record)
    except BaseException:
        store.update_evaluation(ev.id, state="INTERRUPTED", result=ev.result(finished=False))
        raise
    result = ev.result(finished=True)
    store.update_evaluation(ev.id, state="FINISHED", result=result)
    return result
