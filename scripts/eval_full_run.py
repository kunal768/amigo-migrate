"""One full run with a real model: plan, sample, full load, final check, approval, cutover, rollback.

Resets the *development* target first (empty live `app`, no app_next / app_prev / ledger),
then checks at each step that the live schema is exactly what it should be:
  - after the load and final check: live `app` untouched;
  - after approval (cutover): `app` holds the migrated rows, the old `app` is `app_prev`;
  - after rollback: the original `app` is back, unchanged.
The record is appended to eval/results/<date>.jsonl (type "full_run").

Usage: uv run python scripts/eval_full_run.py --endpoint groq-gpt-oss-120b [--tools | --no-tools]
"""

import argparse
import sys
import time
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from amigo import settings  # noqa: E402
from amigo.checker.config import load_config  # noqa: E402
from amigo.engine.dev import reset_target  # noqa: E402
from amigo.models import load_endpoints  # noqa: E402
from amigo.orchestrator.runner import Orchestrator, RunOptions  # noqa: E402
from amigo.orchestrator.store import Store  # noqa: E402
from eval_models import CONFIG, append, now_iso, summarize  # noqa: E402

COMMENT = "live schema before the full run"


def live() -> dict:
    with psycopg.connect(settings.target_read_dsn()) as conn:
        schemas = dict(conn.execute(
            "SELECT nspname, obj_description(oid, 'pg_namespace') FROM pg_namespace WHERE nspname LIKE 'app%'"
        ).fetchall())
        counts = {t: conn.execute(f"SELECT count(*) FROM app.{t}").fetchone()[0] for t in ("customers", "orders")}
        oid = conn.execute("SELECT 'app'::regnamespace::oid").fetchone()[0]
        prev = conn.execute("SELECT to_regnamespace('app_prev')::oid").fetchone()[0]
    return {"app_oid": oid, "prev_oid": prev, "app_comment": schemas.get("app"), "schemas": sorted(schemas),
            "app_counts": counts}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--tools", dest="tools", action="store_true", default=True)
    mode.add_argument("--no-tools", dest="tools", action="store_false")
    args = ap.parse_args()

    endpoint = load_endpoints("configs/models.toml").endpoints[args.endpoint]
    reset_target(load_config(CONFIG), comment=COMMENT)
    before = live()
    store = Store(settings.state_db_path())
    orch = Orchestrator(store)
    steps: list[dict] = []

    def step(name: str, ok: bool, detail) -> None:
        steps.append({"step": name, "ok": ok, "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)

    started = time.monotonic()
    run_id = orch.start(RunOptions(config_path=CONFIG, endpoint=endpoint.name, use_tools=args.tools,
                                   started_by="eval-operator"))
    print(f"{run_id} started ({endpoint.model}, {'tools' if args.tools else 'fenced'})", flush=True)
    run = orch.run(run_id)
    load_s = time.monotonic() - started
    rec = summarize(store, run, endpoint, "tools" if args.tools else "fenced", 1, "full-run", {}, load_s)
    final = [e["payload"] for e in store.events(run_id, "final_check")]
    step("run reached AWAITING_APPROVAL", run["state"] == "AWAITING_APPROVAL",
         run["state"] if run["state"] == "AWAITING_APPROVAL" else f"{run['state']}: {run['failure_reason']}")
    if final:
        step("every final check passed", final[-1]["passed"],
             f"{final[-1]['checks_passed']}/{final[-1]['checks_total']}")
    after_load = live()
    same = lambda a: (a["app_oid"], a["app_counts"]) == (before["app_oid"], before["app_counts"])  # noqa: E731
    step("live app untouched by the load (same schema object, same rows, same comment)",
         same(after_load) and after_load["app_comment"] == COMMENT,
         {"app_oid": after_load["app_oid"], "app_counts": after_load["app_counts"]})

    if run["state"] == "AWAITING_APPROVAL":
        t = time.monotonic()
        run = orch.approve(run_id, "eval-approver")
        cutover_s = time.monotonic() - t
        after_cutover = live()
        step("approval cut over (DONE)", run["state"] == "DONE", f"{run['state']} in {cutover_s:.2f}s")
        step("app now holds the migrated rows", after_cutover["app_oid"] != before["app_oid"]
             and after_cutover["app_counts"]["orders"] > 0, after_cutover["app_counts"])
        step("the previous app is kept as app_prev", "app_prev" in after_cutover["schemas"]
             and after_cutover["prev_oid"] == before["app_oid"], after_cutover["schemas"])

        t = time.monotonic()
        run = orch.rollback(run_id, "eval-approver")
        rollback_s = time.monotonic() - t
        after_rollback = live()
        step("rollback (ROLLED_BACK)", run["state"] == "ROLLED_BACK", f"{run['state']} in {rollback_s:.2f}s")
        # Rollback writes its own audit comment on the restored schema; identity and rows must be the original's.
        step("the original app is back (same schema object, same rows)", same(after_rollback)
             and "restored by rollback" in (after_rollback["app_comment"] or ""), after_rollback)
        step("the migrated schema is set aside as app_next", "app_next" in after_rollback["schemas"]
             and "app_prev" not in after_rollback["schemas"], after_rollback["schemas"])
        rec.update(cutover_s=round(cutover_s, 2), rollback_s=round(rollback_s, 2),
                   migrated_counts=after_cutover["app_counts"])

    chunks = [e["payload"] for e in store.events(run_id, "engine_finished")]
    rec.update(state=run["state"], outcome="passed" if run["state"] == "ROLLED_BACK" else "failed")
    rec.update(type="full_run", key=f"{endpoint.name}|full", finished_at=now_iso(), steps=steps,
               engine_runs=chunks, load_wall_seconds=round(load_s, 1),
               passed=all(s["ok"] for s in steps) and run["state"] == "ROLLED_BACK")
    append(rec)
    print(f"\nFULL RUN: {'PASS' if rec['passed'] else 'FAIL'} ({run_id}, {rec['tokens']['total']} tokens, "
          f"{rec['attempts']} attempt(s), load {load_s:.0f}s)")
    return 0 if rec["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
