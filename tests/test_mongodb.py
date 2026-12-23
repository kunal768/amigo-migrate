"""MongoDB sources (issue #3): the connector, the document checker, and loads that fan one collection out
into two Postgres tables.

The documents come from scripts/seed_mongo.py. By default they live in mongomock, an in-memory MongoDB,
so these tests need no server; with AMIGO_TEST_MONGODB_URI set (CI), they use that real server instead."""

import importlib.util
import json
import os
import sys
from itertools import pairwise

import psycopg
import pytest

from amigo import settings
from amigo.checker import documents
from amigo.checker.config import Column, Config, load_config
from amigo.connectors import open_source
from amigo.connectors.mongodb import MongoSource
from amigo.engine import sandbox
from amigo.engine.runner import finalize, load
from tests.approved import approve

REPO = settings.REPO_ROOT
CONFIG = REPO / "configs" / "shop_mongo.toml"
SQL = REPO / "tests" / "mongo"
_spec = importlib.util.spec_from_file_location("seed_mongo", REPO / "scripts" / "seed_mongo.py")
seed_mongo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_mongo)
SCALE = 0.25  # 500 documents: several chunks of 500 rows for order_items, one or two for orders


@pytest.fixture(scope="module")
def client():
    real = os.environ.get("AMIGO_TEST_MONGODB_URI")
    if real:
        import pymongo

        c = pymongo.MongoClient(real, tz_aware=True)
    else:
        import mongomock

        c = mongomock.MongoClient(tz_aware=True)
    seed_mongo.seed(c["shop"], SCALE)
    yield c, real


@pytest.fixture
def mongo(client, monkeypatch):
    c, real = client
    monkeypatch.setenv("SOURCE_MONGODB_URI", real or "mongodb://in-memory")
    if not real:
        monkeypatch.setattr(MongoSource, "client_factory", staticmethod(lambda uri: _Unclosable(c)))
    yield c["shop"]
    # A full load leaves shop_next loaded or verified, which would block the next test's run.
    with psycopg.connect(settings.staging_dsn()) as conn:
        try:
            conn.execute("UPDATE amigo_meta.runs SET status = 'abandoned' WHERE target_schema = 'shop_next' "
                         "AND status IN ('loading', 'loaded', 'verified')")
        except psycopg.errors.UndefinedTable:
            pass


class _Unclosable:
    """The shared in-memory client: a source's close() must not drop its data."""

    def __init__(self, client):
        self._c = client

    def __getitem__(self, name):
        return self._c[name]

    def close(self):
        pass


def cfg() -> Config:
    return load_config(CONFIG)


def transforms(orders="correct.orders.sql", order_items="correct.order_items.sql") -> dict[str, str]:
    return {"orders": (SQL / orders).read_text(), "order_items": (SQL / order_items).read_text()}


def staging(query: str):
    with psycopg.connect(settings.staging_dsn()) as conn:
        return conn.execute(query).fetchall()


# ============================================================ the config


def test_a_mongodb_config_needs_a_database_and_target_keys_and_has_no_quarantine_yet():
    base = cfg().model_dump()
    with pytest.raises(ValueError, match="needs \\[source\\] database"):
        Config.model_validate(base | {"source": {"kind": "mongodb"}})
    tables = [dict(base["tables"][0], target_key=None), base["tables"][1]]
    with pytest.raises(ValueError, match="needs target_key"):
        Config.model_validate(base | {"tables": tables})
    tables = [dict(base["tables"][0], quarantine={"reason": "x", "orphan_condition": "true"}), base["tables"][1]]
    with pytest.raises(ValueError, match="quarantine isn't supported"):
        Config.model_validate(base | {"tables": tables})
    with pytest.raises(ValueError, match="invariants with a source query"):
        Config.model_validate(base | {"invariants": [{"name": "x", "source": "SELECT 1", "target": "SELECT 1"}]})
    postgres = load_config(REPO / "configs" / "demo.toml").model_dump()
    with pytest.raises(ValueError, match="for MongoDB sources"):
        Config.model_validate(postgres | {"tables": [dict(postgres["tables"][0], rows="x"), postgres["tables"][1]]})


# ============================================================ canonical values


@pytest.mark.parametrize(("value", "type_", "expected"), [
    ("  7.00 ", "numeric", "7.00"), (12.5, "numeric", "12.50"), ("12.5", "numeric", "12.50"), (0.125, "numeric", "0.13"),
    (3, "int", "3"), ("3", "int", "3"), (3.0, "int", "3"),
    ("", "text", None), (None, "text", None), (12345, "text", "12345"), (True, "text", "true"), ("Zoë", "text", "Zoë"),
    ("2025-03-09T07:30:00Z", "timestamp", "2025-03-09T07:30:00.000000Z"),
    ("2025-03-09T02:30:00-05:00", "timestamp", "2025-03-09T07:30:00.000000Z"),
])
def test_document_values_reduce_to_the_text_postgres_prints(value, type_, expected):
    assert documents.canon(value, Column(name="c", type=type_, source="c", target="t.c")) == expected


def test_a_value_of_the_wrong_type_never_matches():
    col = Column(name="c", type="int", source="c", target="t.c")
    assert documents.canon("three", col).startswith("!")


def test_rows_fan_out_one_per_array_element_with_its_position():
    table = cfg().tables[1]
    doc = {"_id": 7, "items": [{"sku": 101, "qty": "2", "price": "1.5"}, {"sku": "A", "qty": 1, "price": 3}]}
    assert documents.doc_rows(doc, table) == [("7", "0", "101", "2", "1.50"), ("7", "1", "A", "1", "3.00")]
    assert documents.doc_rows({"_id": 8}, table) == [] and documents.doc_rows({"_id": 9, "items": "x"}, table) == []


# ============================================================ the connector


def test_describe_shows_landing_tables_and_field_types_but_no_values(mongo):
    with open_source(cfg()) as src:
        described = src.describe(cfg())
    assert list(described["tables"]) == ["amigo_landing.orders"]
    fields = described["documents"]["orders"]["fields"]
    assert set(fields["placed_at"]) == {"date", "string"}  # mixed types are visible
    assert set(fields["total"]) == {"double", "string"} and "items[].qty" in fields
    text = json.dumps(described)
    assert "@example.test" not in text and "SKU-" not in text


def test_chunks_cover_every_document_with_real_ids_as_bounds(mongo):
    with open_source(cfg()) as src:
        chunks = src.plan_chunks(cfg().tables[0], 100)
    ids = [d["_id"] for d in mongo["orders"].find({}, {"_id": 1}).sort("_id", 1)]
    assert chunks[0].lo == ids[0] and chunks[-1].hi == ids[-1] + 1
    assert all(a.hi == b.lo for a, b in pairwise(chunks))
    assert sum(1 for i in ids for c in chunks if c.lo <= i < c.hi) == len(ids)


# ============================================================ loads


def test_one_collection_loads_into_two_tables_and_passes_every_check(mongo):
    summary = load(cfg(), transforms(), db="staging", workers=1)
    assert summary.status == "loaded", summary.problems
    docs = list(mongo["orders"].find())
    (orders,), (items,) = staging("SELECT count(*) FROM shop_next.orders"), staging("SELECT count(*) FROM shop_next.order_items")
    assert orders[0] == len(docs)
    assert items[0] == sum(len(d.get("items") or []) for d in docs) > len(docs)
    report = finalize(summary.run_id, db="staging")
    assert report.passed, [(c.name, [f.message for f in c.failures]) for c in report.checks if not c.passed]
    assert {c.name for c in report.checks} >= {"orders.content_hash", "order_items.row_count", "invariant.items_belong_to_orders"}


@pytest.mark.parametrize(("orders", "items", "caught"), [
    ("bug_total_rounded.orders.sql", "correct.order_items.sql", {"orders.content_hash"}),
    ("correct.orders.sql", "bug_line_from_one.order_items.sql", {"order_items.content_hash"}),
    ("correct.orders.sql", "bug_items_dropped.order_items.sql", {"order_items.row_count"}),
])
def test_planted_document_bugs_are_caught(mongo, orders, items, caught):
    summary = load(cfg(), transforms(orders, items), db="staging", workers=1)
    assert summary.status == "failed"
    assert not [p for p in summary.problems if p.status == "error"], [p.error for p in summary.problems]
    assert caught <= {c for p in summary.problems for c in p.failed_checks}


def test_a_failed_document_chunk_explains_itself_with_sample_rows(mongo):
    summary = load(cfg(), transforms(order_items="bug_line_from_one.order_items.sql"), db="staging", workers=1)
    (problem,) = summary.problems
    (failure,) = [r[0] for r in staging(f"SELECT failure FROM amigo_meta.chunks WHERE run_id = '{summary.run_id}' "
                                        f"AND table_name = 'order_items' AND seq = {problem.seq}")]
    sample = failure["order_items.content_hash"]["samples"][0]
    assert sample["source"]["line"] == "0" and sample["target"]["line"] == "1"
    assert sample["source"]["order_id"] == str(sample["key"])


def test_a_python_transform_can_read_documents_too(mongo, monkeypatch):
    monkeypatch.setattr(sandbox, "docker_command", lambda name, limits: [sys.executable, "-I", "-S", "-c", sandbox.RUNNER])
    code = '''# amigo: python
from decimal import Decimal


def transform(rows):
    for doc in rows:
        for line, item in enumerate(doc.get("items") or []):
            yield {"order_id": doc["_id"], "line": line, "sku": str(item["sku"]), "qty": int(item["qty"]),
                   "price_cents": int(Decimal(str(item["price"]).strip()) * 100)}
'''
    c = cfg()
    tables = [t.model_copy(update={"transform_languages": ["sql", "python"]}) if t.name == "order_items" else t
              for t in c.tables]
    summary = load(c.model_copy(update={"tables": tables}), {**transforms(), "order_items": code}, db="staging",
                   mode="sample", workers=1)
    assert summary.status == "verified", summary.problems


def test_an_agent_dry_run_on_documents_reaches_a_passing_sample(mongo, tmp_path):
    from amigo.models import Completion
    from amigo.models.fake import FakeModelClient
    from amigo.orchestrator.runner import Orchestrator, RunOptions
    from amigo.orchestrator.store import Store

    answer = "\n\n".join(f"```sql\n-- table: {t}\n{s}\n```" for t, s in transforms().items())
    fake = FakeModelClient([Completion(text=answer, input_tokens=100, output_tokens=50, latency_s=0.1)])
    store = Store(tmp_path / "state.sqlite")
    approve(store, CONFIG, REPO / "tasks" / "shop_mongo.md")
    orch = Orchestrator(store, client_factory=lambda ep: fake)
    run_id = orch.start(RunOptions(config_path=str(CONFIG), task_path=str(REPO / "tasks" / "shop_mongo.md"),
                                   dry_run=True, use_tools=False))
    run = orch.run(run_id)
    assert run["state"] == "SAMPLE_PASSED", (run["failure_reason"], run["failure_detail"])
    prompt = "\n".join(m.content for m in fake.requests[0].messages)
    assert "amigo_landing.orders" in prompt and "documents_sampled" in prompt
    assert "@example.test" not in prompt  # field names and types only
