"""Model check (the M3 harness gate in PLAN.md): one real `amigo run` against a model endpoint.

PASS when the run either
  - reaches AWAITING_APPROVAL with every final check passing, or
  - fails cleanly: FAILED with a reason, a complete event trail, within budget,
and in both cases the live `app` schema in the target is untouched.

Usage: uv run python scripts/check_model.py [--endpoint local-ollama] [--tools | --no-tools]
Resets the *development* target first (drops app_next / app_prev / ledger).
"""

import argparse
import json
import subprocess
import sys
import time

sys.path.insert(0, ".")
from amigo import settings
from amigo.checker.config import load_config
from amigo.models import load_endpoints
from amigo.orchestrator.store import Store
from tests.test_orchestrator import live_app_fingerprint, reset_target


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default=None)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--tools", dest="tools", action="store_true", default=None)
    mode.add_argument("--no-tools", dest="tools", action="store_false")
    args = ap.parse_args()

    models = load_endpoints("configs/models.toml")
    endpoint = models.endpoints[args.endpoint or models.default_endpoint]
    reset_target(load_config("configs/demo.toml"))
    before = live_app_fingerprint()

    cmd = [sys.executable, "-m", "amigo.cli", "run", "--endpoint", endpoint.name]
    if args.tools is not None:
        cmd.append("--tools" if args.tools else "--no-tools")
    print(f"== {' '.join(cmd[2:])}  (model {endpoint.model}, {endpoint.locality})", flush=True)
    started = time.monotonic()
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    wall = time.monotonic() - started
    run_id = next((ln.split()[-1] for ln in proc.stderr.splitlines() if ln.startswith("started mig-")), None)
    if not run_id:
        print(proc.stdout, proc.stderr)
        print("MODEL CHECK: FAIL (run did not start)")
        return 1

    store = Store(settings.state_db_path())
    run, events = store.get_run(run_id), store.events(run_id)
    checks: list[tuple[str, bool, str]] = []
    state = run["state"]
    states = [e["payload"]["to"] for e in events if e["type"] == "state"]
    attempts = [e["payload"] for e in events if e["type"] == "attempt_finished"]
    checks.append(("run ended in AWAITING_APPROVAL or FAILED", state in ("AWAITING_APPROVAL", "FAILED"), state))
    if state == "AWAITING_APPROVAL":
        final = [e["payload"] for e in events if e["type"] == "final_check"][-1]
        checks.append(("every final check passed", final["passed"], f"{final['checks_passed']}/{final['checks_total']}"))
    else:
        reason = f"{run['failure_reason']}: {(run['failure_detail'] or '')[:100]}"
        checks.append(("failure has a reason", bool(run["failure_reason"]), reason))
        checks.append(("last state event is FAILED", states[-1] == "FAILED", states[-1]))
    checks.append(("one attempt_finished event per attempt", len(attempts) == run["attempt"],
                   f"{len(attempts)} events, {run['attempt']} attempts"))
    checks.append(("every model call has latency", all("latency_s" in e["payload"] for e in events
                                                       if e["type"] == "model_call"), ""))
    b = run["budgets"]
    checks.append(("within token budget", run["tokens"] <= b["max_tokens"], f"{run['tokens']} <= {b['max_tokens']}"))
    checks.append(("within cost budget", run["cost_usd"] <= b["max_cost_usd"], f"${run['cost_usd']:.4f}"))
    checks.append(("within wall-clock budget", run["wall_seconds"] <= b["max_wall_seconds"] + 60,
                   f"{run['wall_seconds']:.0f}s"))
    after = live_app_fingerprint()
    checks.append(("live app schema untouched", after == before, f"{after}"))

    print(f"\nrun {run_id}: {state} after {run['attempt']} attempt(s), {wall:.0f}s wall")
    print(f"policy {run['policy']}, endpoint {run['endpoint']} ({run['locality']}), tools={bool(run['use_tools'])}")
    print("\nattempt  ok     failure        calls  malformed  in_tok   out_tok  latency_s  cost_usd")
    for i, a in enumerate(attempts, 1):
        print(f"{i:<8} {a['ok']!s:<6} {a['failure']!s:<14} {a['model_calls']:<6} {a['malformed_calls']:<10} "
              f"{a['input_tokens']:<8} {a['output_tokens']:<8} {a['latency_s']:<10} {a['cost_usd']}")
    failed_checks = [e["payload"]["checks"] for e in events if e["type"] == "checks_failed"]
    if failed_checks:
        print("\nchecks that failed, per attempt:", json.dumps(failed_checks))
    print()
    for label, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {label:<42} {detail}")
    passed = all(ok for _, ok, _ in checks)
    print(f"\nMODEL CHECK: {'PASS' if passed else 'FAIL'}")
    reset_target(load_config("configs/demo.toml"))  # don't leave a 1M-row app_next behind
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
