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
    """Copies of configs/, tasks/ and the endpoint fixture, so admin edits and approved drafts in the tests
    never touch the repo. Seed paths are made absolute."""
    configs, tasks = work / "configs", work / "tasks"
    configs.mkdir()
    tasks.mkdir()
    for f in (REPO / "configs").glob("*.toml"):
        if f.stem != "models":
            (configs / f.name).write_text(f.read_text().replace('"../seed/', f'"{REPO}/seed/'))
    for f in (REPO / "tasks").glob("*.md"):
        (tasks / f.name).write_text(f.read_text())
    models = work / "models.toml"
    models.write_text(MODELS.read_text())
    return configs, models


def approve_contracts(state_db: Path, configs: Path) -> None:
    """The seeded contracts, approved by april as `amigo contract approve` records it: runs use only those."""
    from amigo import contracts
    from amigo.orchestrator.store import Store

    store = Store(state_db)
    for name, task in (("demo", "demo"), ("demo_untagged", "demo"), ("shop_mongo", "shop_mongo")):
        if store.latest_approval(str((configs / f"{name}.toml").resolve())) is None:
            contracts.record(store, configs / f"{name}.toml", configs.parent / "tasks" / f"{task}.md", "april", via="cli")


DRAFT_GOAL = ("Move customers and orders from legacy into app. Amounts become integer cents, and orders whose "
              "customer is missing go to quarantine.")


def seed_draft(state_db: Path, configs: Path, models: Path) -> None:
    """A draft of `demo` waiting for review, asked for by oscar: the Review screen shows it against the approved
    demo contract. Drafted through the real drafter, with the stub's answer (tests/fixtures/draft_demo.json)."""
    from amigo import drafts, profile, review
    from amigo.checker.config import load_config
    from amigo.drafter import draft
    from amigo.models import Completion, load_endpoints
    from amigo.models.fake import FakeModelClient
    from amigo.orchestrator.store import Store

    cfg = load_config(configs / "demo.toml")
    endpoint = load_endpoints(str(models)).endpoints["stub-drafter"]
    ddl = drafts.relative_ddl({k: getattr(cfg.target_ddl, k) for k in drafts.DDL_FILES}, configs)
    inputs = drafts.gather(DRAFT_GOAL, profile.source_from_config(cfg), "app", ddl, profile.hidden_columns(cfg), False)
    answer = "```json\n" + (REPO / "tests" / "fixtures" / "draft_demo.json").read_text() + "\n```"
    result = draft(inputs, FakeModelClient([Completion(text=answer, input_tokens=9120, output_tokens=2210, latency_s=0.1)]),
                   endpoint)
    config_path, _ = drafts.write(result, "demo", configs, configs.parent / "tasks", drafts.header(DRAFT_GOAL, endpoint, result))
    store = Store(state_db)
    store.set_draft_request("demo", "oscar", DRAFT_GOAL, endpoint.name, result.usage, review.drafted_contract(config_path))
    store.add_audit("oscar", "operator", "drafted", None, {"name": "demo", "endpoint": endpoint.name, **result.usage})


def seed_ddl_draft(state_db: Path, configs: Path, models: Path) -> None:
    """demo_first: the demo contract pointed at a target DDL that doesn't exist yet (ddl/demo_first/), approved
    by april, with its DDL drafted for oscar through the real DDL drafter and its checks (the stub's answer,
    tests/fixtures/ddl_demo.json), waiting for review: the DDL Review screen and the Target DDL section."""
    from amigo import contracts, drafts, profile
    from amigo.checker.config import load_config
    from amigo.drafter.ddl import draft_ddl
    from amigo.models import Completion, load_endpoints
    from amigo.models.fake import FakeModelClient
    from amigo.orchestrator.store import Store

    planned = drafts.planned_ddl(configs.parent, "demo_first")
    text = (configs / "demo.toml").read_text()
    for key, path in planned.items():
        text = re.sub(rf'^{key} = ".*"$', f'{key} = "{path}"', text, flags=re.MULTILINE)
    (configs / "demo_first.toml").write_text(text)
    store = Store(state_db)
    contracts.record(store, configs / "demo_first.toml", configs.parent / "tasks" / "demo.md", "april", via="cli")
    cfg = load_config(configs / "demo_first.toml")
    endpoint = load_endpoints(str(models)).endpoints["stub-ddl"]
    inputs = drafts.ddl_inputs(cfg, (configs.parent / "tasks" / "demo.md").read_text(), {}, "Money as bigint cents.",
                               profile.source_from_config(cfg), profile.hidden_columns(cfg), False)
    answer = "```json\n" + (REPO / "tests" / "fixtures" / "ddl_demo.json").read_text() + "\n```"
    result = draft_ddl(inputs, FakeModelClient([Completion(text=answer, input_tokens=6480, output_tokens=930, latency_s=0.1)]),
                       endpoint, check=drafts.ddl_check(inputs.tables))
    drafts.write_ddl_draft(result.files, configs.parent, "demo_first")
    store.set_ddl_request("demo_first", "oscar", endpoint.name, result.usage,
                          {"reasons": result.reasons, "open_questions": result.open_questions}, result.files)
    store.add_audit("oscar", "operator", "ddl_drafted", None, {"contract": "demo_first", "endpoint": endpoint.name,
                                                               "attempts": result.attempts, **result.usage})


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
    approve_contracts(state_db, configs)
    store = Store(state_db)
    audit = store.add_audit

    def run(script, started_by: str, config="demo", **opts):
        fake = FakeModelClient(script)
        orch = Orchestrator(store, client_factory=lambda ep: fake)
        run_id = orch.start(RunOptions(config_path=str(configs / f"{config}.toml"), models_path=str(models),
                                       task_path=str(configs.parent / "tasks" / "demo.md"), started_by=started_by,
                                       **opts))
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

    seed_draft(state_db, configs, models)
    seed_ddl_draft(state_db, configs, models)

    return {"rolled_back": rolled, "tool_text": tool_text, "failed": failed, "dry": dry, "awaiting": awaiting,
            "evaluation": evaluation, "password": PASSWORD,
            # Setup's source switch clears the saved source login; the test reconnects it with this.
            # The local Docker reader's URL; .seed.json is git-ignored.
            "source_url": os.environ.get("SOURCE_DSN", "")}


DSN_SLOTS = {"source": "SOURCE_DSN", "staging": "STAGING_DSN", "staging_read": "STAGING_READ_DSN",
             "target_read": "TARGET_READ_DSN", "target_write": "TARGET_WRITE_DSN"}


def serve_fresh(work: Path, state_db: Path, args) -> int:
    """A project made by `amigo init`, with the target's DDL put in ddl/ (as its README asks) and nothing else:
    no connection saved, no contract. The models file is the test fixture's, kept outside the project's
    configs/ (the stub server is reachable only through test-only endpoint configs)."""
    from psycopg.conninfo import conninfo_to_dict

    from amigo import settings
    from amigo.checker.config import load_config
    from amigo.engine.dev import reset_target
    from amigo.project import init_project

    folder = work / "acme"
    if not folder.exists():
        init_project(folder, "acme")
        for name in ("schema", "indexes", "constraints"):
            (folder / "ddl" / f"{name}.sql").write_text((REPO / "seed" / f"target_{name}.sql").read_text())
        reset_target(load_config(REPO / "configs" / "demo.toml"))
        # What a person types on the Setup page, from the development databases: kept in the scratch folder.
        logins = {slot: conninfo_to_dict(os.environ[env]) for slot, env in DSN_SLOTS.items()}
        (work / "connections.json").write_text(json.dumps(logins, indent=2))
        seed_users(state_db)
    for env in DSN_SLOTS.values():  # the server starts with no connection: Setup connects them
        os.environ.pop(env, None)
    models = work / "models.toml"
    models.write_text(MODELS.read_text().replace('default_endpoint = "vllm-internal"', 'default_endpoint = "stub"'))
    (work / "expected.json").write_text(json.dumps({}, indent=2))

    from stub_model import make_server

    stub = make_server(args.stub_port, ["correct"])
    threading.Thread(target=stub.serve_forever, daemon=True).start()

    import uvicorn

    from amigo.api.app import create_app

    settings.PROJECT_ROOT = folder
    app = create_app(state_db=state_db, models_path=models, configs_dir=folder / "configs",
                     tasks_dir=folder / "tasks", ui_dist=REPO / "frontend" / "dist")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--seed-file", default=str(REPO / "frontend" / "e2e" / ".seed.json"))
    ap.add_argument("--seed", choices=["full", "users", "fresh"], default="full",
                    help="full: five seeded runs; users: only the users (recordings); fresh: a new `amigo init` "
                         "project with no connections saved, and only the users (the goal-to-cutover recording)")
    ap.add_argument("--work-dir", help="reuse this directory (state DB, configs) instead of a fresh temp dir")
    ap.add_argument("--stub-port", type=int, default=STUB_PORT)
    args = ap.parse_args()
    work = Path(args.work_dir) if args.work_dir else Path(tempfile.mkdtemp(prefix="amigo-e2e-"))
    work.mkdir(parents=True, exist_ok=True)
    state_db = work / "state.sqlite"
    os.environ["AMIGO_STATE_DB"] = str(state_db)
    if args.seed == "fresh":
        return serve_fresh(work, state_db, args)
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
        approve_contracts(state_db, configs)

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
    app = create_app(state_db=state_db, models_path=models, configs_dir=configs, tasks_dir=work / "tasks",
                     ui_dist=REPO / "frontend" / "dist")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
