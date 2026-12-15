"""Seed realistic runs into a scratch state database and serve the API + built UI.

For the UI's end-to-end tests and screenshots. Runs go through the real
orchestrator and engine against the development databases; the model is the
scripted fake client. Resets the development target first.

    uv run python scripts/e2e_server.py --port 8766 --seed-file frontend/e2e/.seed.json
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

BUGS = REPO / "tests" / "planted_bugs"
STUB_MODELS = REPO / "tests" / "fixtures" / "models_stub.toml"
PASSWORD = "e2e-password-123"
USERS = {"ada": ["admin"], "oscar": ["operator"], "april": ["approver"], "vera": ["viewer"],
         "solo": ["operator", "approver"]}


def fenced(customers="correct.customers.sql", orders="correct.orders.sql"):
    from amigo.models import Completion

    files = {"customers": BUGS / customers, "orders": BUGS / orders}
    return Completion(text="\n".join(f"```sql\n-- table: {t}\n{p.read_text()}\n```" for t, p in files.items()),
                      input_tokens=2400, output_tokens=520, latency_s=3.2, model="stub-correct-transforms")


def text_tool_call():
    from amigo.models import Completion

    return Completion(text='{"name": "submit_transform", "arguments": {"table": "customers", "sql": "..."}}',
                      input_tokens=1900, output_tokens=60, latency_s=1.4, model="qwen2.5-coder:7b")


def seed(state_db: Path) -> dict:
    from amigo.auth import AuthStore
    from amigo.checker.config import load_config
    from amigo.models.fake import FakeModelClient
    from amigo.orchestrator.runner import Orchestrator, RunOptions
    from amigo.orchestrator.store import Store
    from tests.test_orchestrator import reset_target

    reset_target(load_config(REPO / "configs" / "demo.toml"))
    auth = AuthStore(state_db)
    for user, roles in USERS.items():
        auth.create_user(user, PASSWORD, roles)
    store = Store(state_db)

    def run(script, **opts):
        fake = FakeModelClient(script)
        orch = Orchestrator(store, client_factory=lambda ep: fake)
        run_id = orch.start(RunOptions(config_path=str(REPO / "configs" / "demo.toml"), models_path=str(STUB_MODELS),
                                       **opts))
        state = orch.run(run_id)["state"]
        print(f"seeded {run_id}: {state}", flush=True)
        return run_id

    seeds = {
        "tool_text": run([text_tool_call()] * 6, use_tools=True, max_attempts=2, started_by="oscar"),
        "failed": run([fenced(orders="bug7_chunk_boundary_off_by_one.orders.sql")] * 2, max_attempts=2,
                      started_by="oscar"),
        "awaiting": run([fenced("bug1_null_email_dropped.customers.sql"), fenced()], started_by="solo"),
    }
    seeds["password"] = PASSWORD
    return seeds


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--seed-file", default=str(REPO / "frontend" / "e2e" / ".seed.json"))
    args = ap.parse_args()
    state_db = Path(tempfile.mkdtemp(prefix="amigo-e2e-")) / "state.sqlite"
    os.environ["AMIGO_STATE_DB"] = str(state_db)
    seeds = seed(state_db)
    Path(args.seed_file).write_text(json.dumps(seeds, indent=2))

    import uvicorn

    from amigo.api.app import create_app

    app = create_app(state_db=state_db, models_path=STUB_MODELS, ui_dist=REPO / "frontend" / "dist")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
