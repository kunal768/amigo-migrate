"""Small real-model evaluation: dry runs of the demo migration against hosted endpoints.

For each endpoint, run the demo migration N times (default 3) in each mode the
endpoint supports (tools, fenced SQL), as dry runs: sample in staging only, no
target writes. Runs are sequential and paced by the endpoint's rate-limit
settings (amigo/models/ratelimit.py).

Resumable: each run's result is appended to eval/results/<date>.jsonl as soon
as it finishes, and on restart every run already recorded (in any results file
of the same plan) is skipped. A run the provider couldn't serve (persistent
503s) or that hit a daily quota is recorded but not counted, so it runs again
next time.

Daily limits: token and request use per endpoint over the last 24 hours is
summed from the results files, and a run starts only if its worst case still
fits under the provider's daily limit.

Usage:
  uv run python scripts/eval_models.py [--endpoint NAME ...] [--runs 3] [--plan demo-v1]
  uv run python scripts/eval_models.py --status      # what's done and what's left
"""

import argparse
import datetime as dt
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from amigo import settings  # noqa: E402  (loads .env)
from amigo.agent import loop  # noqa: E402
from amigo.models import load_endpoints  # noqa: E402
from amigo.models.ratelimit import provider_of  # noqa: E402
from amigo.orchestrator.runner import Orchestrator, RunOptions  # noqa: E402
from amigo.orchestrator.store import Store  # noqa: E402

RESULTS = settings.REPO_ROOT / "eval" / "results"
CONFIG = "configs/demo_untagged.toml"  # these endpoints are external: no tagged columns
DEFAULT_ENDPOINTS = ["groq-gpt-oss-120b", "groq-qwen3-8-27b", "groq-gpt-oss-20b", "gemini-4-hydrogen"]

# Free-tier daily limits per model (provider docs and response headers, 2026-12-15).
# None: not published; the endpoint is stopped when it reports a used-up daily quota.
DAILY_LIMITS = {"api.groq.com": {"tokens": 200_000, "requests": 100}}
DAILY_MARGIN = 0.95  # stop before the limit, not at it
# Worst case for one run of 3 attempts, used to decide whether a run still fits today.
WORST_CASE = {"tools": {"tokens": 60_000, "requests": 24}, "fenced": {"tokens": 25_000, "requests": 9}}
UNAVAILABLE_PAUSE_S = 120  # after a run the provider couldn't serve
PAUSE_BETWEEN_RUNS_S = 10


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def read_records() -> list[dict]:
    out = []
    for path in sorted(RESULTS.glob("*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:  # a line cut off by a crash: ignore it, the run re-runs
                    continue
    return out


def append(record: dict) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{dt.date.today().isoformat()}.jsonl"
    with path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        f.flush()


def counted(r: dict) -> bool:
    return r.get("type") == "run" and r["outcome"] in ("passed", "failed")


def usage_last_24h(records: list[dict], endpoint: str) -> dict:
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
    rows = [r for r in records if r.get("type") == "run" and r["endpoint"] == endpoint
            and dt.datetime.fromisoformat(r["finished_at"]) >= since]
    return {"tokens": sum(r["tokens"]["total"] for r in rows), "requests": sum(r["model_calls"] for r in rows)}


def fits_today(records: list[dict], endpoint, mode: str) -> tuple[bool, str]:
    limits = DAILY_LIMITS.get(provider_of(endpoint))
    if not limits:
        return True, ""
    used = usage_last_24h(records, endpoint.name)
    for k in ("tokens", "requests"):
        cap = int(limits[k] * DAILY_MARGIN)
        if used[k] + WORST_CASE[mode][k] > cap:
            return False, f"{k}: {used[k]} used in 24h + worst case {WORST_CASE[mode][k]} > {cap}"
    return True, ""


# ---------------------------------------------------------------- one run


class FeedbackTap:
    """Records the text each attempt started from (the feedback the model got), for the analysis."""

    def __init__(self):
        self.texts: dict[int, str] = {}
        self._orig = loop.Agent.attempt
        tap = self

        def attempt(agent, number, user_text):
            tap.texts[number] = user_text
            return tap._orig(agent, number, user_text)
        loop.Agent.attempt = attempt

    def close(self):
        loop.Agent.attempt = self._orig


def run_one(orch: Orchestrator, store: Store, endpoint, mode: str, index: int, plan: str) -> dict:
    tap = FeedbackTap()
    started = time.monotonic()
    try:
        run_id = orch.start(RunOptions(config_path=CONFIG, endpoint=endpoint.name, use_tools=(mode == "tools"),
                                       dry_run=True, started_by="eval"))
        print(f"  {run_id} started", flush=True)
        run = orch.run(run_id)
    finally:
        tap.close()
    return summarize(store, run, endpoint, mode, index, plan, tap.texts, time.monotonic() - started)


def summarize(store: Store, run: dict, endpoint, mode, index, plan, feedback_texts, wall) -> dict:
    events = store.events(run["id"])
    by_type = lambda t: [e for e in events if e["type"] == t]  # noqa: E731
    attempts = []
    for e in by_type("attempt_finished"):
        n, p = e["attempt"], e["payload"]
        attempts.append({
            "attempt": n, "ok": p["ok"], "agent_failure": p["failure"], "agent_detail": p["detail"],
            "checks_failed": sorted({c for x in by_type("checks_failed") if x["attempt"] == n
                                     for c in x["payload"]["checks"]}),
            "malformed": dict(Counter(x["payload"]["kind"] for x in by_type("malformed_call") if x["attempt"] == n)),
            "model_calls": p["model_calls"], "input_tokens": p["input_tokens"], "output_tokens": p["output_tokens"],
            "feedback_in": feedback_texts.get(n), "transforms": p["transforms"],
        })
    retries = [e["payload"] for e in by_type("model_retry")]
    paced = [e["payload"] for e in by_type("model_paced")]
    calls = by_type("model_call")
    tin = sum(c["payload"]["input_tokens"] for c in calls)
    tout = sum(c["payload"]["output_tokens"] for c in calls)
    unavailable = any(a["agent_failure"] == "model_error" and ("rate limited" in (a["agent_detail"] or "")
                                                                or "HTTP 503" in (a["agent_detail"] or ""))
                      for a in attempts)
    if run["state"] == "SAMPLE_PASSED":
        outcome = "passed"
    elif run["failure_reason"] == "quota_exhausted":
        outcome = "quota_exhausted"
    elif unavailable:
        outcome = "provider_unavailable"  # the provider, not the model: not counted, runs again
    else:
        outcome = "failed"
    return {
        "type": "run", "plan": plan, "key": f"{endpoint.name}|{mode}|{index}", "run_id": run["id"],
        "finished_at": now_iso(), "endpoint": endpoint.name, "model": endpoint.model,
        "provider": provider_of(endpoint), "mode": mode, "index": index, "outcome": outcome,
        "state": run["state"], "failure_reason": run["failure_reason"], "failure_detail": run["failure_detail"],
        "attempts": len(attempts), "attempt_details": attempts,
        "malformed": dict(sum((Counter(a["malformed"]) for a in attempts), Counter())),
        "model_calls": len(calls), "tokens": {"input": tin, "output": tout, "total": tin + tout},
        "wall_seconds": round(wall, 1), "run_wall_seconds": run["wall_seconds"],
        "retries": {"count": len(retries), "wait_s": round(sum(r["wait_s"] for r in retries), 1),
                    "by_status": dict(Counter(str(r["status"]) for r in retries)), "events": retries},
        "paced": {"count": len(paced), "wait_s": round(sum(p["wait_s"] for p in paced), 1)},
    }


# ---------------------------------------------------------------- the plan


def plan_keys(models, names: list[str], runs: int) -> list[tuple]:
    keys = []
    for name in names:
        ep = models.endpoints[name]
        for mode in (["tools", "fenced"] if ep.supports_tools else ["fenced"]):
            keys += [(ep, mode, i) for i in range(1, runs + 1)]
    return keys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", action="append", help="default: the four evaluated endpoints")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--plan", default="demo-v1", help="runs of the same plan are skipped once recorded")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    models = load_endpoints("configs/models.toml")
    names = args.endpoint or DEFAULT_ENDPOINTS
    keys = plan_keys(models, names, args.runs)
    store = Store(settings.state_db_path())
    orch = Orchestrator(store)
    stopped: dict[str, str] = {}

    def done() -> set[str]:
        return {r["key"] for r in read_records() if r.get("plan") == args.plan and counted(r)}

    if args.status:
        d = done()
        for ep, mode, i in keys:
            print(f"{'done' if f'{ep.name}|{mode}|{i}' in d else 'todo'}  {ep.name} {mode} {i}")
        for name in names:
            print(name, "last 24h:", usage_last_24h(read_records(), name))
        return 0

    for ep, mode, i in keys:
        key = f"{ep.name}|{mode}|{i}"
        if key in done() or ep.name in stopped:
            continue
        ok, why = fits_today(read_records(), ep, mode)
        if not ok:
            stopped[ep.name] = f"daily limit: {why}"
            append({"type": "endpoint_stopped", "plan": args.plan, "endpoint": ep.name, "at": now_iso(),
                    "reason": "daily_limit", "detail": why})
            print(f"STOP {ep.name}: daily limit ({why})", flush=True)
            continue
        for tries in (1, 2):
            print(f"== {key} (try {tries})", flush=True)
            rec = run_one(orch, store, ep, mode, i, args.plan)
            append(rec)
            print(f"  -> {rec['outcome']} after {rec['attempts']} attempt(s), {rec['tokens']['total']} tokens, "
                  f"{rec['wall_seconds']}s, {rec['retries']['count']} retries", flush=True)
            if rec["outcome"] != "provider_unavailable":
                break
            time.sleep(UNAVAILABLE_PAUSE_S)
        if rec["outcome"] == "quota_exhausted":
            stopped[ep.name] = "daily quota used up (reported by the provider)"
        elif rec["outcome"] == "provider_unavailable":
            stopped[ep.name] = "provider unavailable (persistent 503) on two tries"
        if ep.name in stopped:
            append({"type": "endpoint_stopped", "plan": args.plan, "endpoint": ep.name, "at": now_iso(),
                    "reason": rec["outcome"], "detail": rec["failure_detail"]})
            print(f"STOP {ep.name}: {stopped[ep.name]}", flush=True)
        time.sleep(PAUSE_BETWEEN_RUNS_S)

    left = [k for k in (f"{e.name}|{m}|{i}" for e, m, i in keys) if k not in done()]
    print(f"\n{len(keys) - len(left)}/{len(keys)} runs recorded for plan {args.plan}.")
    for name, why in stopped.items():
        print(f"stopped {name}: {why}")
    if left:
        print("left:", ", ".join(left))
    return 0


if __name__ == "__main__":
    sys.exit(main())
