"""`make demo`: a clean, local Amigo with one sabotaged run to watch.

Starts and seeds the three databases, resets the target, creates three demo
users with fresh passwords (printed once), starts the stub model and the server,
and starts a run where attempt 1 submits a planted bug. No model to install.

    make demo            # then open the printed URL
    make demo-reset      # everything back to a clean state
"""

import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

STATE = REPO / ".demo"
MODELS = REPO / "demo" / "models.toml"
HOST, PORT, STUB_PORT = "127.0.0.1", int(os.environ.get("AMIGO_DEMO_PORT", "8000")), 11557
USERS = {"demo-operator": ["operator", "viewer"], "demo-approver": ["approver", "viewer"],
         "demo-admin": ["admin", "viewer"]}
STARTED = time.monotonic()


def step(msg: str) -> None:
    print(f"[{time.monotonic() - STARTED:5.1f}s] {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"\nmake demo: {msg}", file=sys.stderr)
    sys.exit(1)


def port_free(port: int) -> bool:
    import socket

    with socket.socket() as s:
        return s.connect_ex((HOST, port)) != 0


def main() -> int:
    if shutil.which("docker") is None or subprocess.run(["docker", "info"], check=False, capture_output=True).returncode != 0:
        fail("Docker isn't running. Start Docker Desktop (or the Docker daemon) and try again.")
    for p in (PORT, STUB_PORT):
        if not port_free(p):
            fail(f"port {p} is in use. Stop whatever is using it, or set AMIGO_DEMO_PORT.")
    if not (REPO / ".env").exists():
        shutil.copy(REPO / ".env.example", REPO / ".env")
        step("created .env from .env.example (development passwords)")

    step("starting the databases (the first start seeds ~1.1M rows)")
    if subprocess.run(["docker", "compose", "up", "-d", "--wait"], check=False, cwd=REPO).returncode != 0:
        fail("the databases didn't start; see `docker compose logs`")

    from amigo.checker.config import load_config
    from amigo.engine.dev import reset_target

    reset_target(load_config(REPO / "configs" / "demo.toml"), comment="empty live schema for the demo")
    step("target reset: an empty live `app` schema")

    shutil.rmtree(STATE, ignore_errors=True)
    STATE.mkdir()
    os.environ["AMIGO_STATE_DB"] = str(STATE / "state.sqlite")
    os.environ["AMIGO_MODELS_FILE"] = str(MODELS)

    from amigo.auth import AuthStore

    auth = AuthStore(STATE / "state.sqlite")
    passwords = {u: secrets.token_urlsafe(12) for u in USERS}
    for user, roles in USERS.items():
        auth.create_user(user, passwords[user], roles)
    # The demo's contract is written by hand and approved by the demo approver, as `amigo contract approve` does:
    # runs use only an approved contract.
    from amigo import contracts
    from amigo.orchestrator.store import Store

    contracts.record(Store(STATE / "state.sqlite"), REPO / "configs" / "demo.toml", REPO / "tasks" / "demo.md",
                     "demo-approver", via="cli")
    step("contract approved: configs/demo.toml and tasks/demo.md, by demo-approver")

    from stub_model import make_server

    stub = make_server(STUB_PORT, ["correct"])
    threading.Thread(target=stub.serve_forever, daemon=True).start()

    import httpx
    import uvicorn

    from amigo.api.app import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(), host=HOST, port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)
    base = f"http://{HOST}:{PORT}"
    step(f"server up at {base}")

    with httpx.Client(base_url=base) as http:
        http.post("/api/auth/login", json={"username": "demo-operator", "password": passwords["demo-operator"]}).raise_for_status()
        run = http.post("/api/runs", headers={"X-Amigo-Request": "1"},
                        json={"config": "demo", "endpoint": "stub", "sabotage": True}).json()
    run_id = run["id"]

    print(f"""
Amigo is running at {base}

  Watch the run:  {base}/runs/{run_id}

  Attempt 1 is sabotaged: it drops customers with no email. The checker catches
  it on the sample run, the retry fixes it, and the run waits for approval.

  Demo users (passwords shown only now):
    demo-operator   {passwords['demo-operator']}   start and resume runs
    demo-approver   {passwords['demo-approver']}   approve, reject, roll back
    demo-admin      {passwords['demo-admin']}   users, endpoints, column tags

  Ctrl-C stops the server; the databases keep running. `make demo-reset` cleans up.
""", flush=True)

    with httpx.Client(base_url=base) as http:
        http.post("/api/auth/login", json={"username": "demo-operator", "password": passwords["demo-operator"]})
        state = None
        while state not in ("AWAITING_APPROVAL", "FAILED"):
            time.sleep(1)
            state = http.get(f"/api/runs/{run_id}").json()["state"]
    step(f"run {run_id}: {state} (bug caught, retried, ready for approval)" if state == "AWAITING_APPROVAL"
         else f"run {run_id}: {state}")
    if os.environ.get("AMIGO_DEMO_EXIT_WHEN_READY"):  # used to time the demo
        return 0 if state == "AWAITING_APPROVAL" else 1
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nstopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
