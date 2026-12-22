"""Seed a coherent set of runs into a scratch state database, then serve the
API and the built UI on one origin. For the UI's end-to-end tests and
screenshots only.

Runs go through the real orchestrator, engine and checker against the
development databases. The model is a scripted fake whose answers, model
names, token counts and latencies agree with each run's endpoint; it really
waits for each call's latency, so durations add up. Runs started from the UI
use the stub model server (scripts/stub_model.py), started here.

    uv run python scripts/e2e_server.py --port 8766
"""

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

BUGS = REPO / "tests" / "planted_bugs"


def expected() -> dict:
    """What the UI tests expect, read from the real source (tests/scale.py), never from the ledger."""
    from tests import scale

    tables = ("customers", "orders")
    return {"chunks": {t: scale.chunks(t) for t in tables}, "sample_seqs": {t: scale.sample_seqs(t) for t in tables}}

MODELS = REPO / "tests" / "fixtures" / "models_e2e.toml"
STUB_PORT = 11556
PASSWORD = "e2e-password-123"
USERS = {"ada": ["admin"], "oscar": ["operator"], "april": ["approver"], "vera": ["viewer"],
         "solo": ["operator", "approver"]}


def sql(name: str) -> str:
    """A transform as a model would write it: the test annotations stripped."""
    lines = (BUGS / name).read_text().splitlines()
    body = [ln for ln in lines if not ln.lstrip().startswith("--")]
    return re.sub(r"\s+--.*$", "", "\n".join(body), flags=re.MULTILINE).strip()


def fenced(model: str, latency: float, tokens: tuple[int, int], customers="correct.customers.sql",
           orders="correct.orders.sql"):
    from amigo.models import Completion

    def answer(_messages):
        time.sleep(latency)  # a real wait: run durations must cover model time
        text = "\n\n".join(f"```sql\n-- table: {t}\n{sql(f)}\n```" for t, f in (("customers", customers), ("orders", orders)))
        return Completion(text=text, input_tokens=tokens[0], output_tokens=tokens[1], latency_s=latency, model=model)
    return answer


def text_tool_call(latency: float, tokens: tuple[int, int]):
    from amigo.models import Completion

    def answer(_messages):
        time.sleep(latency)
        return Completion(text='{"name": "submit_transform", "arguments": {"table": "customers", "sql": "INSERT INTO ..."}}',
                          input_tokens=tokens[0], output_tokens=tokens[1], latency_s=latency, model="qwen2.5-coder:7b")
    return answer


def private_configs(work: Path) -> tuple[Path, Path]:
    """Copies of configs/ and the endpoint fixture, so admin edits in the tests
    never touch the repo. Seed paths are made absolute."""
    configs = work / "configs"
    configs.mkdir()
    for f in (REPO / "configs").glob("*.toml"):
        if f.stem != "models":
            (configs / f.name).write_text(f.read_text().replace('"../seed/', f'"{REPO}/seed/'))
    models = work / "models.toml"
    models.write_text(MODELS.read_text())
    return configs, models


def seed_users(state_db: Path) -> None:
    from amigo.auth import AuthStore

    auth = AuthStore(state_db)
    for user, roles in USERS.items():
        if not auth.get_user(user):
            auth.create_user(user, PASSWORD, roles)


def seed(state_db: Path, configs: Path, models: Path) -> dict:
    from amigo.auth import AuthStore
    from amigo.checker.config import load_config
    from amigo.engine.dev import reset_target
    from amigo.models.fake import FakeModelClient
    from amigo.orchestrator.runner import Orchestrator, RunOptions
    from amigo.orchestrator.store import Store

    reset_target(load_config(REPO / "configs" / "demo.toml"))
    auth = AuthStore(state_db)
    for user, roles in USERS.items():
        auth.create_user(user, PASSWORD, roles)
    store = Store(state_db)
    audit = store.add_audit

    def run(script, started_by: str, config="demo", **opts):
        fake = FakeModelClient(script)
        orch = Orchestrator(store, client_factory=lambda ep: fake)
        run_id = orch.start(RunOptions(config_path=str(configs / f"{config}.toml"), models_path=str(models),
                                       started_by=started_by, **opts))
        r = store.get_run(run_id)
        audit(started_by, "operator", "run_started", run_id, {"config": config, "endpoint": r["endpoint"],
              "policy": r["policy"], "dry_run": bool(r["dry_run"]), "config_hash": r["config_hash"]})
        state = orch.run(run_id)["state"]
        print(f"seeded {run_id}: {state}", flush=True)
        return orch, run_id

    audit("ada", "admin", "login", None, {"client": "10.0.4.12"})
    auth.create_token("oscar", "nightly-ci", ttl_s=90 * 86400)  # a CI job that starts dry runs
    audit("ada", "admin", "token_created", None, {"username": "oscar", "name": "nightly-ci", "expires_in_days": 90})
    audit("vera", "-", "login_failed", None, {"client": "10.0.4.31"})
    audit("vera", "viewer", "login", None, {"client": "10.0.4.31"})

    # 1. A run that was approved, cut over, then rolled back.
    orch, rolled = run([fenced("llama-3.3-70b-instruct", 2.4, (2310, 512))], "oscar", endpoint="vllm-internal")
    h = store.get_run(rolled)["config_hash"]
    orch.approve(rolled, "april")
    audit("april", "approver", "approved", rolled, {"config_hash": h})
    orch.rollback(rolled, "april")
    audit("april", "approver", "rolled_back", rolled, {"config_hash": h})

    # 2. A laptop model that writes its tool calls as plain text.
    _, tool_text = run([text_tool_call(1.3 + 0.1 * i, (1890 + 140 * i, 58)) for i in range(6)], "oscar",
                       endpoint="local-qwen", use_tools=True, max_attempts=2)
    audit("vera", "viewer", "denied", None, {"permission": "operate", "method": "POST", "path": "/api/runs"})

    # 3. The same model in fenced-SQL mode: valid SQL, but it fails the checks twice.
    _, failed = run([fenced("qwen2.5-coder:7b", 3.1, (2120, 431), orders="bug7_chunk_boundary_off_by_one.orders.sql"),
                     fenced("qwen2.5-coder:7b", 2.8, (2860, 446), orders="bug4_amount_rounded.orders.sql")],
                    "oscar", endpoint="local-qwen", use_tools=False, max_attempts=2)

    # 4. A dry run of the untagged (synthetic data) config on an external endpoint.
    _, dry = run([fenced("gpt-oss-120b", 1.9, (2290, 498))], "solo", config="demo_untagged",
                 endpoint="gateway-external", policy="raw", dry_run=True)

    # 5. Waiting for approval: attempt 1 drops customers with no email, attempt 2 is right.
    _, awaiting = run([fenced("llama-3.3-70b-instruct", 2.6, (2310, 509), customers="bug1_null_email_dropped.customers.sql"),
                       fenced("llama-3.3-70b-instruct", 2.2, (3070, 516))], "solo", endpoint="vllm-internal")

    # 6. A model evaluation (amigo eval): two tasks, two runs each, on the external endpoint.
    from amigo.evaluation import load_suite, make_plan
    from amigo.evaluation.runner import run_plan

    m = ("gpt-oss-120b", 0.2)
    eval_fake = FakeModelClient([
        fenced(*m, (2290, 498)),  # write 1: right first time
        fenced(*m, (2310, 505), orders="bug4_amount_rounded.orders.sql"), fenced(*m, (3050, 512)),  # write 2
        fenced(*m, (3120, 470)),  # repair-timezone 1: fixed on its first own attempt
        *[fenced(*m, (3100 + 40 * i, 480), customers="bug3_created_at_as_utc.customers.sql") for i in range(3)],
    ])
    plan = make_plan(load_suite(REPO / "evals" / "demo.toml", REPO), str(models), "gateway-external", "fenced",
                     ["write", "repair-timezone"], 2)
    evaluation = run_plan(plan, Orchestrator(store, client_factory=lambda ep: eval_fake), store, str(models),
                          started_by="oscar")["id"]
    print(f"seeded {evaluation}", flush=True)

    return {"rolled_back": rolled, "tool_text": tool_text, "failed": failed, "dry": dry, "awaiting": awaiting,
            "evaluation": evaluation, "password": PASSWORD,
            # Setup's source switch clears the saved source login; the test reconnects it with this.
            # The local Docker reader's URL; .seed.json is git-ignored.
            "source_url": os.environ.get("SOURCE_DSN", "")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--seed-file", default=str(REPO / "frontend" / "e2e" / ".seed.json"))
    ap.add_argument("--seed", choices=["full", "users"], default="full",
                    help="full: five seeded runs; users: only the users (recordings)")
    ap.add_argument("--work-dir", help="reuse this directory (state DB, configs) instead of a fresh temp dir")
    ap.add_argument("--stub-port", type=int, default=STUB_PORT)
    args = ap.parse_args()
    work = Path(args.work_dir) if args.work_dir else Path(tempfile.mkdtemp(prefix="amigo-e2e-"))
    work.mkdir(parents=True, exist_ok=True)
    state_db = work / "state.sqlite"
    os.environ["AMIGO_STATE_DB"] = str(state_db)
    if (work / "configs").exists():
        configs, models = work / "configs", work / "models.toml"
    else:
        configs, models = private_configs(work)
    if args.seed == "full":
        seeds = seed(state_db, configs, models) | {"expected": expected()}
        Path(args.seed_file).write_text(json.dumps(seeds, indent=2))
    else:
        (work / "expected.json").write_text(json.dumps(expected(), indent=2))
        from amigo.checker.config import load_config
        from amigo.engine.dev import reset_target

        if not args.work_dir or not (work / ".target-reset").exists():  # a restart keeps the run in flight
            reset_target(load_config(REPO / "configs" / "demo.toml"))
            (work / ".target-reset").touch()
        seed_users(state_db)

    # The stub model for runs started from the UI: correct SQL; the sabotage path
    # (chosen per run) submits planted bug 1 on attempt 1.
    from stub_model import make_server

    stub = make_server(args.stub_port, ["correct"])
    threading.Thread(target=stub.serve_forever, daemon=True).start()

    import uvicorn

    # Connections saved from the UI (Setup) go to this scratch folder's .env, never the checkout's.
    from amigo import settings
    from amigo.api.app import create_app

    settings.PROJECT_ROOT = work
    app = create_app(state_db=state_db, models_path=models, configs_dir=configs, tasks_dir=REPO / "tasks",
                     ui_dist=REPO / "frontend" / "dist")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
