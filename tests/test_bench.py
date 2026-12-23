"""Milestone 7: MigrationBench with a scripted model. A run produces a valid result file, pass@k is right,
the hidden reference never reaches a prompt, and only `amigo bench` may drop a contract's sensitive tags
(CLAUDE.md), only on a bench dataset and only for an endpoint not marked internal."""

import json
import re
from pathlib import Path

import pytest

from amigo.bench import (
    FORMAT,
    MAX_ATTEMPTS,
    TEMPERATURE,
    check_kind,
    failure_kinds,
    load_datasets,
    pass_at_k,
    summarize,
)
from amigo.bench.datasets import StripRefused, strip_tags
from amigo.bench.runner import Bench, source_query
from amigo.checker.config import load_config
from amigo.models import Completion
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.store import Store
from tests.test_drafter import found, reference_expressions

REPO = Path(__file__).resolve().parent.parent
BENCH = REPO / "bench"
BUGS = REPO / "tests" / "planted_bugs"
DRAFT = REPO / "tests" / "fixtures" / "draft_demo.json"


def sql(name: str) -> str:
    lines = [ln for ln in (BUGS / name).read_text().splitlines() if not ln.lstrip().startswith("--")]
    return re.sub(r"\s+--.*$", "", "\n".join(lines), flags=re.MULTILINE).strip()


class Model:
    """One endpoint that drafts (for the drafter's system prompt) and writes transforms (otherwise), and
    keeps every prompt it was sent."""

    def __init__(self, customers="correct.customers.sql", orders="correct.orders.sql"):
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self.customers, self.orders = customers, orders

    def __call__(self, endpoint):
        return self

    def complete(self, messages, tools, *, strict, timeout_s) -> Completion:
        text = "\n".join(m.content or "" for m in messages)
        self.prompts.append(text)
        self.systems.append(messages[0].content)
        if messages[0].content.startswith("You draft a data migration contract"):
            answer = "```json\n" + DRAFT.read_text() + "\n```"
        else:
            answer = "\n\n".join(f"```sql\n-- table: {t}\n{sql(f)}\n```"
                                 for t, f in (("customers", self.customers), ("orders", self.orders)))
        return Completion(text=answer, input_tokens=len(text) // 4, output_tokens=len(answer) // 4, latency_s=0.01,
                          model="scripted")


def models_file(tmp_path: Path, locality: str = "internal", extra: str = "") -> Path:
    path = tmp_path / f"models-{locality}{'-x' if extra else ''}.toml"
    path.write_text(f'''default_endpoint = "scripted"
[endpoints.scripted]
base_url = "http://127.0.0.1:11556/v1"
model = "scripted-model"
locality = "{locality}"
context_window = 32768
supports_tools = false
prices = {{ input = 1.0, cached_input = 1.0, output = 2.0 }}
{extra}''')
    return path


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "state.sqlite")


# ------------------------------------------------------------------ pass@k


@pytest.mark.parametrize(("n", "c", "k", "want"), [
    (3, 0, 1, 0.0), (3, 1, 1, 0.3333), (3, 3, 1, 1.0), (3, 1, 3, 1.0), (3, 0, 3, 0.0),
    (5, 2, 3, 0.9),        # 1 - C(3,3)/C(5,3) = 1 - 1/10
    (10, 3, 1, 0.3), (10, 3, 3, 0.7083),   # 1 - C(7,3)/C(10,3) = 1 - 35/120
    (2, 1, 3, None),       # fewer runs than k: not defined
])
def test_pass_at_k_is_the_unbiased_estimator(n, c, k, want):
    assert pass_at_k(n, c, k) == want


def test_the_summary_counts_unavailable_runs_for_neither_side():
    runs = [{"outcome": o, "attempts": a, "failure_kinds": f, "tokens": {"input": 10, "output": 5}, "cost_usd": 0.1,
             "wall_seconds": 1.0} for o, a, f in
            [("passed", 1, []), ("failed", 3, ["hash", "quarantine"]), ("passed", 2, []), ("unavailable", 0, ["model_error"])]]
    s = summarize(runs)
    assert (s["runs"], s["counted"], s["passed"], s["unavailable"], s["not_run"]) == (4, 3, 2, 1, 0)
    assert s["pass_at_1"] == 0.6667 and s["pass_at_3"] == 1.0
    assert s["failure_kinds"] == {"hash": 1, "quarantine": 1} and s["mean_attempts"] == 2.0
    assert s["cost_usd"] == 0.4 and s["tokens"] == {"input": 40, "output": 20}


def test_failure_kinds_name_what_the_checker_reports():
    assert [check_kind(c) for c in ("orders.row_count", "orders.content_hash", "orders.quarantine",
                                    "invariant.x", "constraint.fk")] == ["row_count", "hash", "quarantine", "invariant", "constraint"]
    assert failure_kinds([], "malformed") == ["malformed"]
    assert failure_kinds(["orders.content_hash"], "checks") == ["hash"]
    # No transform reached the checker: the reason is the kind, not "other".
    assert [check_kind(c) for c in ("sql_error", "missing_table", "engine_error")] == ["sql_error", "missing_table",
                                                                                       "engine_error"]


def test_every_dataset_is_found_and_pinned_by_its_files():
    found_ = load_datasets(BENCH)
    assert set(found_) == {"demo-planted", "pagila", "chinook", "pagila-mongo"}
    d = found_["chinook"]
    assert d.fingerprint() == d.fingerprint() and len(d.fingerprint()) == 64
    assert any(p.name == "config.toml" for p in d.files()) and any(p.name == "task.md" for p in d.files())


# ------------------------------------------------------------------ runs with the scripted model


def test_a_transform_run_writes_a_valid_result_file_and_the_reference_never_reaches_a_prompt(tmp_path, store):
    model = Model()
    bench = Bench(store, str(models_file(tmp_path)), client_factory=model)
    path, result = bench.run(load_datasets(BENCH)["demo-planted"], "transform", "scripted", 2, tmp_path / "results")
    assert path.parent == tmp_path / "results" / "demo-planted" / "transform"
    on_disk = json.loads(path.read_text())
    assert on_disk == result and on_disk["format"] == FORMAT
    for key in ("amigo_version", "date", "dataset", "track", "endpoint", "settings", "summary", "runs"):
        assert key in on_disk
    assert on_disk["dataset"]["fingerprint"] == load_datasets(BENCH)["demo-planted"].fingerprint()
    assert on_disk["endpoint"].items() >= {"model": "scripted-model", "locality": "internal", "kind": "local"}.items()
    assert on_disk["settings"]["seeds"] == [1, 2] and on_disk["settings"]["temperature"] == TEMPERATURE
    assert on_disk["settings"]["max_attempts"] == MAX_ATTEMPTS and on_disk["tags_stripped"] is False
    assert [r["outcome"] for r in on_disk["runs"]] == ["passed", "passed"]
    assert all(r["grade"]["passed"] and r["grade"]["checks_total"] > 0 for r in on_disk["runs"])
    assert on_disk["summary"]["pass_at_1"] == 1.0 and on_disk["summary"]["pass_at_3"] is None  # 2 runs < 3
    assert found(reference_expressions("demo-planted"), "\n".join(model.prompts)) == []


def test_a_wrong_transform_fails_with_the_checkers_kinds(tmp_path, store):
    bench = Bench(store, str(models_file(tmp_path)), client_factory=Model(orders="bug4_amount_rounded.orders.sql"))
    _, result = bench.run(load_datasets(BENCH)["demo-planted"], "transform", "scripted", 1, tmp_path / "results")
    run = result["runs"][0]
    assert run["outcome"] == "failed" and run["attempts"] == MAX_ATTEMPTS
    assert run["failure_kinds"] and set(run["failure_kinds"]) <= {"hash", "invariant", "row_count", "quarantine"}
    assert result["summary"]["pass_at_1"] == 0.0


def test_an_e2e_run_drafts_compares_and_grades_against_the_reference(tmp_path, store):
    model = Model()
    bench = Bench(store, str(models_file(tmp_path)), client_factory=model, query=source_query())
    _, result = bench.run(load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    run = result["runs"][0]
    assert run["draft"]["valid"] and run["draft"]["config"].startswith("#")
    closeness = run["draft"]["compare"]
    assert closeness["tables"] == {"found": 2, "total": 2, "ratio": 1.0, "missing": [], "extra": []}
    assert closeness["keys"]["ratio"] == 1.0
    assert closeness["rules"]["detail"]["orders"] in ("same rows", "different rows")
    assert set(closeness["sensitive_tags"]) >= {"recall", "precision"}
    assert run["outcome"] == "passed", run
    assert run["tokens"]["input"] > 0 and run["cost_usd"] > 0  # drafting and transform calls both counted
    everything = "\n".join(model.prompts)
    assert found(reference_expressions("demo-planted"), everything) == []
    assert "bench/reference" not in everything


# ------------------------------------------------------------------ dropping tags (CLAUDE.md)


def test_an_external_endpoint_runs_a_bench_dataset_with_its_tags_dropped_and_says_so(tmp_path, store):
    model = Model()
    bench = Bench(store, str(models_file(tmp_path, "external")), client_factory=model)
    _, result = bench.run(load_datasets(BENCH)["demo-planted"], "transform", "scripted", 1, tmp_path / "results")
    assert result["tags_stripped"] is True and "public sample data" in result["tags_stripped_reason"]
    run = store.get_run(result["runs"][0]["run_id"])
    assert run["snapshot"]["tags_stripped"]["dataset"] == "demo-planted"
    assert not any(c["sensitive"] for t in run["snapshot"]["checker_config"]["tables"] for c in t["columns"])
    assert result["runs"][0]["outcome"] == "passed"
    # the file on disk keeps its tags: the drop is in memory only
    assert any(t.sensitive_columns() for t in load_config(BENCH / "reference" / "demo-planted" / "config.toml").tables)


def test_an_internal_endpoint_keeps_the_tags(tmp_path, store):
    bench = Bench(store, str(models_file(tmp_path)), client_factory=Model())
    _, result = bench.run(load_datasets(BENCH)["demo-planted"], "transform", "scripted", 1, tmp_path / "results")
    run = store.get_run(result["runs"][0]["run_id"])
    assert result["tags_stripped"] is False and "tags_stripped" not in run["snapshot"]
    assert any(c["sensitive"] for t in run["snapshot"]["checker_config"]["tables"] for c in t["columns"])


def opts(tmp_path, **kw):
    base = {"config_path": str(BENCH / "reference" / "demo-planted" / "config.toml"),
            "task_path": str(BENCH / "datasets" / "demo-planted" / "task.md"),
            "models_path": str(models_file(tmp_path, "external")), "dry_run": True, "require_approval": False,
            "started_by": "bench:bench-test", "bench_strip_tags": "demo-planted"}
    return RunOptions(**(base | kw))


@pytest.mark.parametrize(("change", "why"), [
    ({"started_by": "cli"}, "only `amigo bench`"),
    ({"started_by": "april"}, "only `amigo bench`"),
    ({"bench_strip_tags": "customers"}, "not a MigrationBench dataset"),
    ({"bench_strip_tags": "pagila"}, "reads more than the pagila dataset's source"),
    ({"config_path": str(REPO / "configs" / "shop_mongo.toml"), "bench_strip_tags": "pagila-mongo"},
     "reads more than the pagila-mongo dataset's source"),
])
def test_no_run_but_a_bench_run_on_its_own_dataset_drops_tags(tmp_path, store, change, why):
    with pytest.raises(RunRefused, match=re.escape(why)):
        Orchestrator(store, client_factory=Model()).start(opts(tmp_path, **change))


def test_a_bench_run_on_an_internal_endpoint_may_not_drop_tags(tmp_path, store):
    with pytest.raises(RunRefused, match="an internal endpoint keeps the sensitive tags"):
        Orchestrator(store, client_factory=Model()).start(opts(tmp_path, models_path=str(models_file(tmp_path))))
    cfg = load_config(BENCH / "reference" / "chinook" / "config.toml")
    with pytest.raises(StripRefused):
        strip_tags(cfg, "chinook", "bench:x", "internal")
    assert not any(t.sensitive_columns() for t in strip_tags(cfg, "chinook", "bench:x", "external").tables)


def test_only_the_bench_runner_asks_for_tags_to_be_dropped():
    """The API, the CLI's run commands and everything else never set bench_strip_tags."""
    users = sorted(str(p.relative_to(REPO)) for p in (REPO / "amigo").rglob("*.py") if "bench_strip_tags" in p.read_text())
    assert users == ["amigo/bench/runner.py", "amigo/orchestrator/runner.py"]


def test_a_draft_prompt_that_cant_fit_the_endpoint_is_refused_not_cut():
    """Ollama cuts a prompt longer than its context without saying so; a free tier refuses one over its
    per-minute limit. The drafters check both before each call."""
    from amigo.drafter import DraftError, _check_cost
    from amigo.models import Endpoint, Message

    prompt = [Message(role="user", content="x" * 40_000)]  # about 20,000 tokens at the worst-case estimate
    small = Endpoint(name="small", base_url="http://localhost:11434/v1", model="m", locality="internal",
                     context_window=16_384, max_output_tokens=4096)
    with pytest.raises(DraftError, match="don't fit small's context window of 16,384 tokens"):
        _check_cost(prompt, small, {"cost_usd": 0.0}, 1.0)
    capped = small.model_copy(update={"name": "capped", "context_window": 131_072, "tokens_per_minute": 8000})
    with pytest.raises(DraftError, match="over capped's limit of 8,000 tokens per minute"):
        _check_cost(prompt, capped, {"cost_usd": 0.0}, 1.0)
    _check_cost(prompt, small.model_copy(update={"context_window": 131_072}), {"cost_usd": 0.0}, 1.0)  # fits


def test_a_model_that_refuses_a_temperature_gets_only_the_seed_and_the_file_says_so(tmp_path, store):
    from amigo.bench.runner import seeded
    from amigo.models import load_endpoints

    claude = load_endpoints(REPO / "configs" / "models.toml").endpoints["claude-sonnet-5-6"]
    assert not claude.accepts_temperature
    assert (seeded(claude, 2).temperature, seeded(claude, 2).seed) == (None, 2)
    qwen = load_endpoints(REPO / "configs" / "models.toml").endpoints["local-ollama"]
    assert (seeded(qwen, 1).temperature, seeded(qwen, 1).seed) == (TEMPERATURE, 1)


def test_a_draft_the_endpoint_never_answers_is_unavailable_not_a_crash(tmp_path, store):
    from amigo.models import ModelError

    class Down(Model):
        def complete(self, messages, tools, *, strict, timeout_s):
            raise ModelError("HTTP 400 client_error", category="client_error")

    bench = Bench(store, str(models_file(tmp_path)), client_factory=Down())
    _, result = bench.run(load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    assert result["runs"][0]["outcome"] == "unavailable" and result["summary"]["counted"] == 0


def test_a_draft_too_large_for_the_context_window_is_not_run_and_says_why(tmp_path, store):
    model = Model()
    path = models_file(tmp_path, extra="max_output_tokens = 30000\n")
    _, result = Bench(store, str(path), client_factory=model).run(
        load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    run = result["runs"][0]
    assert run["outcome"] == "not_run" and run["failure_kinds"] == ["draft_too_large"]
    assert result["summary"]["counted"] == 0 and result["summary"]["not_run"] == 1
    assert "context window" in run["draft"]["refused"] and run["draft"]["errors"]
    assert model.prompts == []  # never sent


def test_a_draft_over_the_tokens_per_minute_limit_is_unavailable(tmp_path, store):
    path = models_file(tmp_path, extra="tokens_per_minute = 1000\n")
    _, result = Bench(store, str(path), client_factory=Model()).run(
        load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    run = result["runs"][0]
    assert run["outcome"] == "unavailable" and run["failure_kinds"] == ["rate_limit"]
    assert "tokens per minute" in run["draft"]["refused"] and result["summary"]["counted"] == 0


def test_the_result_file_holds_the_hashes_of_the_prompts_the_model_was_sent(tmp_path, store):
    import hashlib

    model = Model()
    bench = Bench(store, str(models_file(tmp_path)), client_factory=model, query=source_query())
    _, result = bench.run(load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    sha = {hashlib.sha256(s.encode()).hexdigest() for s in model.systems}
    prompts = result["prompts"]
    assert prompts["draft_sha256"] in sha
    # The scripted endpoint is fenced: no tool definitions, so the transform hash covers the system prompt.
    assert prompts["transform_mode"] == "fenced"
    assert prompts["transform_sha256"] in {hashlib.sha256((s + "\n[]").encode()).hexdigest() for s in model.systems}
    mongo = Bench(store, str(models_file(tmp_path)), client_factory=model)
    from amigo.bench.runner import prompt_hashes
    assert prompt_hashes("mongodb", False)["draft_sha256"] != prompts["draft_sha256"]
    assert prompt_hashes("postgres", True)["transform_sha256"] != prompts["transform_sha256"]
    del mongo


def test_a_draft_that_times_out_is_a_failure(tmp_path, store):
    from amigo.models import ModelError

    class Slow(Model):
        def complete(self, messages, tools, *, strict, timeout_s):
            raise ModelError("connection_error (ReadTimeout)", category="connection_error")

    _, result = Bench(store, str(models_file(tmp_path)), client_factory=Slow()).run(
        load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    run = result["runs"][0]
    assert run["outcome"] == "failed" and run["failure_kinds"] == ["timeout"] and result["summary"]["counted"] == 1


def test_a_draft_whose_sql_does_not_run_fails_the_run_not_the_bench(tmp_path, store):
    class BadSql(Model):
        def complete(self, messages, tools, *, strict, timeout_s):
            done = super().complete(messages, tools, strict=strict, timeout_s=timeout_s)
            if messages[0].content.startswith("You draft a data migration contract"):
                done.text = done.text.replace('"s.email"', '"s.email[1]"', 1)
            return done

    _, result = Bench(store, str(models_file(tmp_path)), client_factory=BadSql(), query=source_query()).run(
        load_datasets(BENCH)["demo-planted"], "e2e", "scripted", 1, tmp_path / "results")
    run = result["runs"][0]
    assert run["outcome"] == "failed" and run["failure_kinds"] == ["draft_sql_error"], run
    from amigo.engine.connections import connect_reader
    with connect_reader("staging") as conn:  # its sample load was released: the next run isn't blocked
        assert conn.execute("SELECT count(*) FROM amigo_meta.runs WHERE status = 'loading'").fetchone()[0] == 0
