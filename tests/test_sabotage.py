"""The sabotage demo: on a stub endpoint, attempt 1 submits planted bug 1 and the
checker catches it; attempt 2 is correct. Real HTTP to the stub server."""

import importlib.util
import threading

import pytest

from amigo import settings
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.store import Store
from tests.approved import approve

REPO = settings.REPO_ROOT


@pytest.fixture(scope="module")
def stub_port():
    spec = importlib.util.spec_from_file_location("stub_model", REPO / "scripts" / "stub_model.py")
    stub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stub)
    server = stub.make_server(0, ["correct"])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()


def models_file(tmp_path, port: int) -> str:
    path = tmp_path / "models.toml"
    path.write_text(f'''default_endpoint = "stub"
[endpoints.stub]
base_url = "http://127.0.0.1:{port}/v1"
model = "amigo-stub-replay"
locality = "internal"
context_window = 32768
supports_tools = false
stub = true
''')
    return str(path)


def test_sabotage_is_refused_on_a_real_endpoint(tmp_path):
    orch = Orchestrator(Store(tmp_path / "s.sqlite"))
    approve(orch.store)
    with pytest.raises(RunRefused, match="stub endpoint"):
        orch.start(RunOptions(sabotage=True))  # configs/models.toml: local-ollama, not a stub


def test_sabotage_fails_attempt_1_and_the_retry_passes(tmp_path, stub_port):
    store = Store(tmp_path / "s.sqlite")
    approve(store)
    orch = Orchestrator(store)
    run_id = orch.start(RunOptions(models_path=models_file(tmp_path, stub_port), sabotage=True, dry_run=True))
    run = store.get_run(run_id)
    assert run["sabotage"] == 1 and "/sabotage/v1" in run["snapshot"]["endpoint"]["base_url"]
    run = orch.run(run_id)
    assert run["state"] == "SAMPLE_PASSED" and run["attempt"] == 2
    failed = store.events(run_id, "checks_failed")
    assert len(failed) == 1 and "customers.row_count" in failed[0]["payload"]["checks"]
    sql = [e["payload"]["transforms"]["customers"] for e in store.events(run_id, "attempt_finished")]
    assert "email IS NOT NULL" in sql[0] and "email IS NOT NULL" not in sql[1]


def test_without_sabotage_the_stub_is_right_first_time(tmp_path, stub_port):
    store = Store(tmp_path / "s.sqlite")
    approve(store)
    orch = Orchestrator(store)
    run = orch.run(orch.start(RunOptions(models_path=models_file(tmp_path, stub_port), dry_run=True)))
    assert run["state"] == "SAMPLE_PASSED" and run["attempt"] == 1
