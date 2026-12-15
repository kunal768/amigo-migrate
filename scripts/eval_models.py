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

Providers run in parallel (one thread each; their limits are separate), and
endpoints of one provider run one after another. Model calls overlap, but the
sample loads take turns: every dry run rebuilds app_next in staging.

Usage:
  uv run python scripts/eval_models.py [--endpoint NAME ...] [--runs 3] [--plan demo-v2]
  uv run python scripts/eval_models.py --status      # what's done and what's left
"""

import argparse
import fcntl
import datetime as dt
import json
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from amigo import settings  # noqa: E402  (loads .env)

os.environ.pop("ANTHROPIC_API_KEY", None)  # never used: the Claude endpoint reads AMIGO_CLAUDE_KEY
from amigo.agent import loop  # noqa: E402
from amigo.engine import runner as engine  # noqa: E402
from amigo.models import load_endpoints  # noqa: E402
from amigo.models.ratelimit import provider_of  # noqa: E402
from amigo.orchestrator import runner as orchestrator_runner  # noqa: E402
from amigo.orchestrator.runner import Orchestrator, RunOptions  # noqa: E402
from amigo.orchestrator.store import Store  # noqa: E402

RESULTS = settings.REPO_ROOT / "eval" / "results"
CONFIG = "configs/demo_untagged.toml"  # these endpoints are external: no tagged columns
DEFAULT_ENDPOINTS = ["groq-gpt-oss-120b", "groq-qwen3-8-27b", "groq-gpt-oss-20b", "gemini-4-hydrogen"]

# Free-tier daily limits per model (provider docs and response headers, 2026-12-15).
# None: not published; the endpoint is stopped when it reports a used-up daily quota.
# "day": "rolling" (the last 24 hours) or "pacific" (since midnight America/Los_Angeles).
DAILY_LIMITS = {
    "api.groq.com": {"tokens": 200_000, "requests": 100, "day": "rolling"},
    "generativelanguage.googleapis.com": {"requests": 20, "day": "pacific"},  # 503s count too
}
DAILY_MARGIN = 0.95  # stop before the limit, not at it
# Worst case for one run of 3 attempts, used to decide whether a run still fits today.
WORST_CASE = {"tools": {"tokens": 60_000, "requests": 24}, "fenced": {"tokens": 25_000, "requests": 9}}
# Under a small daily request quota the worst case never fits; use a typical run instead, and rely on
# the provider's daily-quota error to stop the endpoint cleanly.
TYPICAL_REQUESTS = {"tools": 4, "fenced": 2}
SMALL_REQUEST_QUOTA = 50
UNAVAILABLE_PAUSE_S = 120  # after a run the provider couldn't serve
UNAVAILABLE_LIMIT_S = 1800  # then defer the endpoint: 30 minutes of 503s in all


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


_append_lock = threading.Lock()


def append(record: dict) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{dt.date.today().isoformat()}.jsonl"
    with _append_lock, path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        f.flush()


def counted(r: dict) -> bool:
    return r.get("type") == "run" and r["outcome"] in ("passed", "failed")


def window_start(day: str) -> dt.datetime:
    now = dt.datetime.now(dt.timezone.utc)
    if day == "pacific":
        from zoneinfo import ZoneInfo
        local = now.astimezone(ZoneInfo("America/Los_Angeles"))
        return local.replace(hour=0, minute=0, second=0, microsecond=0)
    return now - dt.timedelta(hours=24)


def requests_of(r: dict) -> int:
    """Requests the provider saw: answered calls, retried ones, and calls that failed outright."""
    if "requests" in r:
        return r["requests"]
    return r["model_calls"] + r["retries"]["count"]


def usage_since(records: list[dict], endpoint: str, since: dt.datetime) -> dict:
    rows = [r for r in records if r.get("type") in ("run", "full_run") and r["endpoint"] == endpoint
            and dt.datetime.fromisoformat(r["finished_at"]) >= since]
    return {"tokens": sum(r["tokens"]["total"] for r in rows), "requests": sum(requests_of(r) for r in rows)}


def usage_last_24h(records: list[dict], endpoint: str) -> dict:
    return usage_since(records, endpoint, window_start("rolling"))


QUOTA_SINCE: dict[str, dt.datetime] = {}  # --quota-since ENDPOINT=TIME: a new key; earlier usage was another key's


def fits_today(records: list[dict], endpoint, mode: str) -> tuple[bool, str]:
    limits = DAILY_LIMITS.get(provider_of(endpoint))
    if not limits:
        return True, ""
    since = window_start(limits["day"])
    used = usage_since(records, endpoint.name, max(since, QUOTA_SINCE.get(endpoint.name, since)))
    for k in ("tokens", "requests"):
        if k not in limits:
            continue
        cap = int(limits[k] * DAILY_MARGIN)
        need = WORST_CASE[mode][k]
        if k == "requests" and limits[k] < SMALL_REQUEST_QUOTA:
            need = TYPICAL_REQUESTS[mode]
        if used[k] + need > cap:
            return False, f"{k}: {used[k]} used today + {need} for this run > {cap}"
    return True, ""


# ---------------------------------------------------------------- one run


_local = threading.local()
_engine_lock = threading.Lock()


def instrument() -> None:
    """Script-level hooks, installed once: record the text each attempt started from (the feedback
    the model got) per thread, and let one sample load at a time use staging."""
    attempt, load = loop.Agent.attempt, engine.load

    def tapped_attempt(agent, number, user_text):
        _local.texts[number] = user_text
        return attempt(agent, number, user_text)

    def serialized_load(*args, **kwargs):
        waited = time.monotonic()
        RESULTS.mkdir(parents=True, exist_ok=True)
        # A thread lock for this process, a file lock for other eval processes on the same staging database.
        with _engine_lock, (RESULTS / ".staging.lock").open("w") as lockfile:
            fcntl.flock(lockfile, fcntl.LOCK_EX)
            _local.engine_wait += time.monotonic() - waited
            return load(*args, **kwargs)

    loop.Agent.attempt, engine.load = tapped_attempt, serialized_load


def run_one(orch: Orchestrator, store: Store, endpoint, mode: str, index: int, plan: str) -> dict:
    _local.texts, _local.engine_wait = {}, 0.0
    started = time.monotonic()
    run_id = orch.start(RunOptions(config_path=CONFIG, endpoint=endpoint.name, use_tools=(mode == "tools"),
                                   dry_run=True, started_by="eval"))
    log(f"  {endpoint.name} {mode} {index}: {run_id} started")
    run = orch.run(run_id)
    rec = summarize(store, run, endpoint, mode, index, plan, _local.texts, time.monotonic() - started)
    rec["staging_wait_s"] = round(_local.engine_wait, 1)  # waiting for the other provider's sample load
    return rec


def log(msg: str) -> None:
    print(f"{dt.datetime.now().strftime('%H:%M:%S')} {msg}", flush=True)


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
        "model_calls": len(calls),
        "requests": len(calls) + len(retries) + sum(1 for a in attempts if a["agent_failure"] in (
            "model_error", "quota_exhausted", "timeout", "refusal")) + sum(a["malformed"].get("rejected_by_endpoint", 0)
                                                                          for a in attempts),
        "tokens": {"input": tin, "output": tout, "total": tin + tout},
        "cost_usd": round(run.get("cost_usd") or 0.0, 6),
        "wall_seconds": round(wall, 1), "run_wall_seconds": run["wall_seconds"],
        "retries": {"count": len(retries), "wait_s": round(sum(r["wait_s"] for r in retries), 1),
                    "by_status": dict(Counter(str(r["status"]) for r in retries)), "events": retries},
        "paced": {"count": len(paced), "wait_s": round(sum(p["wait_s"] for p in paced), 1)},
    }


# ---------------------------------------------------------------- the plan


def plan_keys(models, names: list[str], runs: int, fenced_first: bool = False) -> list[tuple]:
    keys = []
    for name in names:
        ep = models.endpoints[name]
        modes = ["tools", "fenced"] if ep.supports_tools else ["fenced"]
        for mode in (sorted(modes) if fenced_first else modes):
            keys += [(ep, mode, i) for i in range(1, runs + 1)]
    return keys


COST_PER_RUN: float | None = None  # --max-cost-per-run: each run's cost budget (Amigo enforces it per call)
COST_TOTAL: float | None = None  # --max-cost-total: a priced endpoint stops before a run that could cross it


def spent_usd(records: list[dict], endpoint: str) -> float:
    return sum(r.get("cost_usd") or 0.0 for r in records if r.get("type") in ("run", "full_run")
               and r.get("endpoint") == endpoint)


def limit_run_cost(per_run: float) -> None:
    """Every run started by this process gets `per_run` as its cost budget (never more than the config's)."""
    load = orchestrator_runner.load_endpoints

    def capped(path):
        cfg = load(path)
        return cfg.model_copy(update={"budgets": cfg.budgets.model_copy(
            update={"max_cost_usd": min(cfg.budgets.max_cost_usd, per_run)})})

    orchestrator_runner.load_endpoints = capped


QUOTA_RECHECK_S = 600  # --wait-for-quota: how often to look again
QUOTA_MAX_WAIT_S = 26 * 3600


def run_endpoints(endpoints: list, keys: list[tuple], plan: str, wait_for_quota: bool = False) -> dict[str, str]:
    """One provider's endpoints, one after another. Returns {endpoint: why it stopped early}."""
    store = Store(settings.state_db_path())
    orch = Orchestrator(store)
    stopped: dict[str, str] = {}
    unavailable_s: Counter = Counter()

    def done() -> set[str]:
        return {r["key"] for r in read_records() if r.get("plan") == plan and counted(r)}

    def stop(ep, reason: str, detail: str) -> None:
        stopped[ep.name] = f"{reason}: {detail}"
        append({"type": "endpoint_stopped", "plan": plan, "endpoint": ep.name, "at": now_iso(),
                "reason": reason, "detail": detail})
        log(f"STOP {ep.name}: {reason}: {detail}")

    for ep, mode, i in keys:
        key = f"{ep.name}|{mode}|{i}"
        if ep not in endpoints or key in done() or ep.name in stopped:
            continue
        priced = ep.prices.input or ep.prices.output
        if priced and COST_TOTAL is not None:
            spent = spent_usd(read_records(), ep.name)
            if spent + (COST_PER_RUN or COST_TOTAL) > COST_TOTAL:
                stop(ep, "cost_budget", f"${spent:.4f} spent + up to ${COST_PER_RUN or COST_TOTAL:.2f} for the next "
                                        f"run > ${COST_TOTAL:.2f}")
                continue
        ok, why = fits_today(read_records(), ep, mode)
        waited = 0
        while not ok and wait_for_quota and waited < QUOTA_MAX_WAIT_S:  # usage leaves the window over time
            if waited == 0:
                log(f"WAIT {key}: daily limit ({why}); checking every {QUOTA_RECHECK_S // 60} min")
            time.sleep(QUOTA_RECHECK_S)
            waited += QUOTA_RECHECK_S
            ok, why = fits_today(read_records(), ep, mode)
        if not ok:  # a smaller run (fenced) may still fit
            append({"type": "run_deferred", "plan": plan, "key": key, "endpoint": ep.name, "at": now_iso(),
                    "reason": "daily_limit", "detail": why})
            log(f"DEFER {key}: daily limit ({why})")
            continue
        while True:
            started = time.monotonic()
            rec = run_one(orch, store, ep, mode, i, plan)
            append(rec)
            log(f"  -> {key}: {rec['outcome']} after {rec['attempts']} attempt(s), {rec['tokens']['total']} tokens, "
                f"{rec['wall_seconds']}s, {rec['retries']['count']} retries")
            if rec["outcome"] != "provider_unavailable":
                break
            unavailable_s[ep.name] += time.monotonic() - started + UNAVAILABLE_PAUSE_S
            if unavailable_s[ep.name] >= UNAVAILABLE_LIMIT_S:
                stop(ep, "provider_unavailable", f"HTTP 503 for {unavailable_s[ep.name] / 60:.0f} minutes of retries; "
                     f"last: {rec['failure_detail']}")
                break
            time.sleep(UNAVAILABLE_PAUSE_S)
        if rec["outcome"] == "quota_exhausted":
            stop(ep, "quota_exhausted", rec["failure_detail"] or "daily quota used up")
    return stopped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", action="append", help="default: the four evaluated endpoints")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--plan", default="demo-v3", help="runs of the same plan are skipped once recorded")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--fenced-first", action="store_true", help="fenced-SQL runs before tools runs")
    ap.add_argument("--start-at", help="ISO time with zone: wait until then (e.g. a quota reset)")
    ap.add_argument("--quota-since", action="append", default=[], metavar="ENDPOINT=TIME",
                    help="count that endpoint's daily usage only from TIME (ISO, with zone): a new API key")
    ap.add_argument("--max-cost-per-run", type=float, help="USD; a run's cost budget, checked before every call")
    ap.add_argument("--max-cost-total", type=float, help="USD per priced endpoint, over every recorded run")
    ap.add_argument("--mode", choices=["tools", "fenced"], help="only this mode")
    ap.add_argument("--wait-for-quota", action="store_true",
                    help="when a run doesn't fit the daily limit, wait until it does instead of deferring it")
    ap.add_argument("--per-endpoint", action="store_true",
                    help="one thread per endpoint, not per provider (when each model has its own limits)")
    args = ap.parse_args()

    global COST_PER_RUN, COST_TOTAL
    COST_PER_RUN, COST_TOTAL = args.max_cost_per_run, args.max_cost_total
    if COST_PER_RUN is not None:
        limit_run_cost(COST_PER_RUN)
    for item in args.quota_since:
        name, _, when = item.partition("=")
        QUOTA_SINCE[name] = dt.datetime.fromisoformat(when)
    models = load_endpoints("configs/models.toml")
    names = args.endpoint or DEFAULT_ENDPOINTS
    keys = [k for k in plan_keys(models, names, args.runs, args.fenced_first) if args.mode in (None, k[1])]
    if args.start_at and not args.status:
        wait = (dt.datetime.fromisoformat(args.start_at) - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if wait > 0:
            log(f"waiting {wait / 3600:.1f} h until {args.start_at}")
            time.sleep(wait)

    def done() -> set[str]:
        return {r["key"] for r in read_records() if r.get("plan") == args.plan and counted(r)}

    if args.status:
        d = done()
        for ep, mode, i in keys:
            print(f"{'done' if f'{ep.name}|{mode}|{i}' in d else 'todo'}  {ep.name} {mode} {i}")
        for name in names:
            limits = DAILY_LIMITS.get(provider_of(models.endpoints[name]), {"day": "rolling"})
            print(name, f"used ({limits['day']} day):",
                  usage_since(read_records(), name, window_start(limits["day"])))
        return 0

    instrument()
    by_provider: dict[str, list] = {}
    for name in names:
        ep = models.endpoints[name]
        by_provider.setdefault(ep.name if args.per_endpoint else provider_of(ep), []).append(ep)
    stopped: dict[str, str] = {}
    threads = [threading.Thread(target=lambda eps=eps: stopped.update(run_endpoints(eps, keys, args.plan, args.wait_for_quota)),
                                name=provider) for provider, eps in by_provider.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    left = [k for k in (f"{e.name}|{m}|{i}" for e, m, i in keys) if k not in done()]
    log(f"{len(keys) - len(left)}/{len(keys)} runs recorded for plan {args.plan}.")
    for name, why in stopped.items():
        log(f"stopped {name}: {why}")
    if left:
        log("left: " + ", ".join(left))
    return 0


if __name__ == "__main__":
    sys.exit(main())
