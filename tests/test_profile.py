"""The source profiler (amigo/profile/): the demo and Pagila sources, MongoDB paths, sampling, and the rule
that a default profile holds no raw values.

Pagila is loaded with bench/datasets/pagila/load.sh when the source doesn't have it yet (a pinned 3 MB
download, cached in bench/.cache/).
"""

import importlib.util
import json
import re
import subprocess

import psycopg
import pytest
from fastapi.testclient import TestClient

from amigo import profile, settings
from amigo.api.app import create_app
from amigo.checker.config import load_config
from amigo.orchestrator import feedback
from amigo.profile import mongodb as mongo_profile
from amigo.profile import postgres as pg_profile

REPO = settings.REPO_ROOT
_spec = importlib.util.spec_from_file_location("seed_mongo", REPO / "scripts" / "seed_mongo.py")
seed_mongo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_mongo)


def source_q(sql: str, params=()):
    with psycopg.connect(settings.source_dsn(), autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


@pytest.fixture(scope="module")
def pagila():
    if source_q("SELECT to_regclass('pagila.payment')")[0][0] is None:
        subprocess.run([str(REPO / "bench" / "datasets" / "pagila" / "load.sh")], check=True, capture_output=True)
    return profile.build_profile(profile.ProfileSource("postgres", schemas=["pagila"]))


@pytest.fixture(scope="module")
def demo():
    return profile.build_profile(profile.ProfileSource("postgres", schemas=["legacy"]))


def tables(p: dict) -> dict:
    return {t["name"]: t for t in p["tables"]}


def column(t: dict, name: str) -> dict:
    return next(c for c in t["columns"] if c["name"] == name)


# ------------------------------------------------------------------ the demo source

def test_demo_profile(demo):
    assert demo["schema_version"] == profile.SCHEMA_VERSION and demo["source"] == {"kind": "postgres",
                                                                                  "schemas": ["legacy"]}
    t = tables(demo)
    assert set(t) == {"legacy.customers", "legacy.orders"}
    for name, entry in t.items():
        assert entry["row_count"] == source_q(f"SELECT count(*) FROM {name}")[0][0]
        assert entry["primary_key"] == ["id"] and entry["key_candidates"] == ["id"]
    customers, orders = t["legacy.customers"], t["legacy.orders"]
    email = column(customers, "email")
    nulls, empty = source_q("SELECT count(*) FILTER (WHERE email IS NULL), count(*) FILTER (WHERE email = '') "
                            "FROM legacy.customers")[0]
    if not customers["sampled"]:
        assert (email["nulls"], email["empty"]) == (nulls, empty)
    amount = column(orders, "amount")
    assert amount["padded"] > 0 and amount["numeric_like"] > 0 and "min" not in amount  # text: lengths only
    assert column(orders, "placed_at")["min"] <= column(orders, "placed_at")["max"]

    [fk] = demo["likely_foreign_keys"]
    assert (fk["table"], fk["column"], fk["references"]) == (
        "legacy.orders", "customer_id", {"table": "legacy.customers", "column": "id"})
    orphans = source_q("SELECT count(*) FROM legacy.orders o WHERE o.customer_id IS NOT NULL AND NOT EXISTS "
                       "(SELECT 1 FROM legacy.customers c WHERE c.id = o.customer_id)")[0][0]
    assert fk["orphan_rows"] > 0
    if not orders["sampled"]:
        assert fk["orphan_rows"] == orphans

    kinds = {(i["kind"], i.get("column")) for i in demo["suggested_invariants"] if i["table"] == "legacy.orders"}
    assert {("row_count", None), ("money_sum", "amount"), ("value_counts", "status"), ("foreign_key", None)} <= kinds
    money = next(i for i in demo["suggested_invariants"] if i["kind"] == "money_sum")
    assert money["source"] == "SELECT sum(btrim(amount)::numeric) FROM legacy.orders"
    assert source_q(money["source"])[0][0] > 0  # the suggested query runs on the source


# ------------------------------------------------------------------ Pagila

def test_pagila_profile(pagila):
    t = tables(pagila)
    assert len(t) == 15 and "pagila.payment" in t  # partitions are profiled through their parent
    assert not any(re.search(r"payment_p\d", name) for name in t)
    assert t["pagila.payment"]["row_count"] == 16055
    customer = t["pagila.customer"]
    assert column(customer, "email")["nulls"] == 3 and column(customer, "address_id")["nulls"] == 4
    assert column(customer, "email")["not_lowercase"] == 596  # emails are in capitals: lower() is needed
    assert customer["primary_key"] == ["customer_id"]
    assert {"store_id"} <= {c for fk in customer["foreign_keys"] for c in fk["columns"]}
    assert t["pagila.film_actor"]["primary_key"] == ["actor_id", "film_id"]

    likely = {(f["table"], f["column"]): f for f in pagila["likely_foreign_keys"]}
    payment_customer = likely[("pagila.payment", "customer_id")]
    assert payment_customer["references"] == {"table": "pagila.customer", "column": "customer_id"}
    assert payment_customer["orphan_rows"] == 6  # the planted orphan payments
    assert likely[("pagila.customer", "address_id")]["orphan_rows"] == 0  # the FK was dropped; NULLs aren't orphans
    assert all(f["references"]["table"] != "pagila.film_category" for f in pagila["likely_foreign_keys"])

    money = {i["column"] for i in pagila["suggested_invariants"] if i["kind"] == "money_sum"}
    assert {"amount", "rental_rate", "replacement_cost"} <= money
    assert not any("_id" in c for c in money)
    statuses = {(i["table"], i["column"]) for i in pagila["suggested_invariants"] if i["kind"] == "value_counts"}
    assert ("pagila.customer", "active") in statuses and ("pagila.film", "rating") in statuses
    for inv in pagila["suggested_invariants"]:
        if "source" in inv:
            source_q(inv["source"])  # every suggested query runs as amigo_reader


def test_full_size_pagila_profiles_in_under_a_minute(pagila):
    assert pagila["seconds"] < 60  # Pagila has one size; the milestone 3 gate


def test_large_tables_are_sampled_and_say_so(monkeypatch):
    monkeypatch.setattr(pg_profile, "SAMPLE_ABOVE", 5000)
    monkeypatch.setattr(pg_profile, "SAMPLE_ROWS", 2000)
    p = profile.build_profile(profile.ProfileSource("postgres", schemas=["pagila"]))
    t = tables(p)
    rental = t["pagila.rental"]
    assert rental["sampled"] and 1000 < rental["sample_rows"] < 3000 and rental["row_count"] == 16044
    assert all(c.get("distinct_estimated") for c in rental["columns"])
    assert "rental_id" in rental["key_candidates"]  # checked against the whole table, not the sample
    assert not t["pagila.customer"]["sampled"] and t["pagila.customer"]["sample_rows"] is None
    again = profile.build_profile(profile.ProfileSource("postgres", schemas=["pagila"]))
    assert tables(again)["pagila.rental"]["sample_rows"] == rental["sample_rows"]  # REPEATABLE


# ------------------------------------------------------------------ no raw values

IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
NUMBERISH = re.compile(r"^[-+]?[\d.,:%]+$|^\d{4}-\d\d-\d\d")


def candidate_strings(p: dict) -> set[str]:
    """Every string in the profile, its words, and runs of two and three words: what a leaked value would
    look like. Numbers and dates are left out (numeric and date min/max are allowed)."""
    out: set[str] = set()

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str):
            words = [w for w in re.split(r"[\s(),=|'\"]+", v) if w]
            out.add(v)
            out.update(words)
            out.update(" ".join(words[i:i + n]) for n in (2, 3) for i in range(len(words) - n + 1))

    walk(p)
    return {s for s in out if len(s) >= 3 and not NUMBERISH.match(s)}


def catalog_names(schemas: list[str]) -> set[str]:
    rows = source_q("""
        SELECT n.nspname, c.relname, a.attname, format_type(a.atttypid, NULL) FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = ANY(%s) AND a.attnum > 0""", (schemas,))
    return {x for r in rows for x in r} | {f"{r[0]}.{r[1]}" for r in rows}


def leaked_values(p: dict, schemas: list[str]) -> list[tuple[str, str, str]]:
    """Raw text values of the source that appear in the profile, found in SQL (no table comes into Python)."""
    names = catalog_names(schemas)
    candidates = sorted(s for s in candidate_strings(p) if s not in names)
    columns = source_q("""
        SELECT n.nspname, c.relname, a.attname, t.typcategory = 'A' FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_type t ON t.oid = a.atttypid
        LEFT JOIN pg_type e ON e.oid = t.typelem
        WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') AND NOT c.relispartition AND a.attnum > 0
          AND NOT a.attisdropped AND (t.typcategory IN ('S', 'E') OR (t.typcategory = 'A' AND e.typcategory = 'S'))""",
                       (schemas,))
    hits = []
    for schema, table, col, array in columns:
        value = f"unnest({psycopg.sql.Identifier(col).as_string(None)})" if array else \
            f"{psycopg.sql.Identifier(col).as_string(None)}::text"
        rows = source_q(f'SELECT DISTINCT v FROM (SELECT {value} AS v FROM "{schema}"."{table}") x '
                        "WHERE v = ANY(%s) LIMIT 5", (candidates,))
        hits += [(f"{schema}.{table}", col, r[0]) for r in rows]
    return hits


def test_the_default_profile_holds_no_raw_text_value(pagila, demo):
    assert pagila["raw_values"] is False and demo["raw_values"] is False
    assert leaked_values(pagila, ["pagila"]) == []
    assert leaked_values(demo, ["legacy"]) == []
    assert not any("top_values" in c for p in (pagila, demo) for t in p["tables"] for c in t["columns"])


def test_the_leak_finder_finds_top_values(pagila):
    """The control for the test above: with top values on, the same finder sees them."""
    with_values = profile.build_profile(profile.ProfileSource("postgres", schemas=["pagila"]), top_values=True)
    assert with_values["raw_values"] is True
    leaked = leaked_values(with_values, ["pagila"])
    assert ("pagila.film", "rating", "PG-13") in leaked
    rating = column(tables(with_values)["pagila.film"], "rating")
    assert {v["value"] for v in rating["top_values"]} == {"G", "PG", "PG-13", "R", "NC-17"}


def test_top_values_skip_tagged_and_personal_columns():
    cfg = load_config(REPO / "configs" / "demo.toml")
    hide = profile.hidden_columns(cfg)
    assert ("legacy.customers", "email") in hide and ("legacy.customers", "phone") in hide
    p = profile.build_profile(profile.ProfileSource("postgres", schemas=["legacy"]), top_values=True,
                              hide={("legacy.orders", "status")})
    orders = tables(p)["legacy.orders"]
    assert "top_values" not in column(orders, "status")  # tagged (here, by hand): never
    p = profile.build_profile(profile.ProfileSource("postgres", schemas=["legacy"]), top_values=True)
    assert "top_values" in column(tables(p)["legacy.orders"], "status")
    from amigo.personal import looks_personal

    assert looks_personal("email") and looks_personal("phone_number") and looks_personal("customer.email")
    assert not looks_personal("status") and not looks_personal("customer.id")


def test_feedback_sends_top_values_to_internal_endpoints_only():
    p = profile.build_profile(profile.ProfileSource("postgres", schemas=["legacy"]), top_values=True)
    external = feedback.profile_for_model(p, internal=False)
    internal = feedback.profile_for_model(p, internal=True)
    assert "top_values" not in json.dumps(external) and external["raw_values"] is False
    assert "top_values" in json.dumps(internal)
    for shown in (external, internal):
        assert "profiled_at" not in shown and "seconds" not in shown  # the same source gives the same text
    assert "top_values" not in feedback.render_profile(p, internal=False)
    assert p["raw_values"] is True and any("top_values" in c for t in p["tables"] for c in t["columns"])  # untouched


def prompt_profile(text: str) -> dict:
    """The profile as a prompt carries it: the JSON inside the untrusted_data fence."""
    body = text.split("\n", 1)[1].rsplit("\n", 1)[0]
    return json.loads(body)


# A numeric, a date and a low-cardinality enum column, tagged by hand.
TAGGED = {("pagila.payment", "amount"), ("pagila.rental", "rental_date"), ("pagila.film", "rating")}


def hidden_entries(p: dict, tagged: set) -> list[tuple[str, str, dict]]:
    from amigo.personal import looks_personal

    out = []
    for t in p["tables"]:
        entries = [(c["name"], c) for c in t["columns"]] if "columns" in t else list(t["fields"].items())
        out += [(t["name"], n, e) for n, e in entries if (t["name"], n) in tagged or looks_personal(n)]
    return out


def test_no_stat_of_a_tagged_or_personal_column_reaches_a_non_internal_prompt(pagila):
    full = profile.build_profile(profile.ProfileSource("postgres", schemas=["pagila"]), top_values=True)
    before = hidden_entries(full, TAGGED)  # the control: unstripped, these columns have stats
    assert all(len(entry) > 2 for _, _, entry in before)
    shown = prompt_profile(feedback.render_profile(full, internal=False, tagged=TAGGED))
    hidden = hidden_entries(shown, TAGGED)
    assert {(t, c) for t, c, _ in hidden} >= TAGGED | {("pagila.customer", "email"), ("pagila.staff", "password")}
    for table, col, entry in hidden:
        assert set(entry) <= {"name", "type"}, (table, col, entry)
    for fk in shown["likely_foreign_keys"]:
        assert (fk["table"], fk["column"]) not in TAGGED
    for inv in shown["suggested_invariants"]:
        assert (inv["table"], inv.get("column")) not in TAGGED, inv
    assert "top_values" not in json.dumps(shown)
    film = tables(shown)["pagila.film"]
    assert column(film, "rental_rate")["min"] is not None  # other columns keep their stats
    assert column(tables(shown)["pagila.rental"], "return_date")["min"] is not None
    # Tagged columns are stripped for internal endpoints too; personal-looking ones are not.
    inside = prompt_profile(feedback.render_profile(full, internal=True, tagged=TAGGED))
    assert set(column(tables(inside)["pagila.payment"], "amount")) <= {"name", "type"}
    assert "nulls" in column(tables(inside)["pagila.customer"], "email")


def test_the_stripped_profile_holds_no_text_value_and_no_min_or_max_of_tagged_columns(pagila):
    """The leak test on what a non-internal endpoint gets: no source text value, and no min or max of a
    tagged numeric or date column, by structure and by value."""
    full = profile.build_profile(profile.ProfileSource("postgres", schemas=["pagila"]), top_values=True)
    shown = prompt_profile(feedback.render_profile(full, internal=False, tagged=TAGGED))
    assert leaked_values(shown, ["pagila"]) == []
    for table, col in (("pagila.payment", "amount"), ("pagila.rental", "rental_date")):
        entry = column(tables(shown)[table], col)
        assert "min" not in entry and "max" not in entry
    text = json.dumps(shown)
    lo, hi = source_q("SELECT min(rental_date)::text, max(rental_date)::text FROM pagila.rental")[0]
    others = {str(c.get(k)) for t in shown["tables"] for c in t["columns"] for k in ("min", "max")}
    for value in (lo, hi):
        if value not in others:  # the same instant as another column's min would be that column's, not a leak
            assert value not in text


# ------------------------------------------------------------------ MongoDB

@pytest.fixture(scope="module")
def shop():
    import mongomock

    client = mongomock.MongoClient(tz_aware=True)
    seed_mongo.seed(client["shop"], 0.25)
    return client["shop"]


def test_mongodb_paths_with_type_counts(shop):
    [orders] = mongo_profile.profile_database(shop)
    n = shop["orders"].count_documents({})
    assert orders["name"] == "orders" and orders["row_count"] == n and not orders["sampled"]
    assert orders["chunkable"] and orders["key_candidates"] == ["_id"] and orders["id_types"] == {"int": n}
    f = orders["fields"]
    assert f["_id"]["types"] == {"int": n}
    assert set(f["total"]["types"]) == {"double", "string"} and f["total"]["padded"] > 0
    assert f["customer"]["missing_rate"] > 0
    assert {"null", "string"} <= set(f["customer.email"]["types"])
    assert f["items"]["types"].get("array") and "array_length" in f["items"]
    assert set(f["items[].qty"]["types"]) == {"int", "string"}
    assert f["items[].qty"]["missing_rate"] is None  # array elements: counted per element, not per document
    assert {"date", "string"} <= set(f["placed_at"]["types"])
    elements = next(i for i in mongo_profile_invariants(orders) if i["name"] == "orders.items[].elements")
    assert elements["expected"] == sum(len(d.get("items") or []) for d in shop["orders"].find())


def mongo_profile_invariants(collection: dict) -> list[dict]:
    from amigo.profile import suggest

    return suggest.mongodb_invariants([collection])


def test_mongodb_profile_holds_no_raw_string(shop):
    [orders] = mongo_profile.profile_database(shop)
    strings: set[str] = set()

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and len(v.strip()) >= 3 and not NUMBERISH.match(v.strip()):
            strings.add(v)
            strings.add(v.strip())

    for doc in shop["orders"].find():
        walk(doc)
    paths = {p for p in orders["fields"]} | {p.rsplit(".", 1)[-1].replace("[]", "") for p in orders["fields"]}
    leaked = (candidate_strings({"t": [orders]}) - paths) & strings
    assert leaked == set()
    [with_values] = mongo_profile.profile_database(shop, top_values=True)
    assert (candidate_strings({"t": [with_values]}) - paths) & strings  # the control: top values do show


def test_mongodb_tagged_and_personal_paths_are_stripped(shop):
    [orders] = mongo_profile.profile_database(shop, top_values=True)
    shown = feedback.profile_for_model({"tables": [orders]}, internal=False, tagged={("orders", "total")})
    f = shown["tables"][0]["fields"]
    assert f["total"] == {"types": ["double", "string"]}
    assert set(f["customer.email"]) == {"types"} and set(f["customer.name"]) == {"types"}
    assert "top_values" not in json.dumps(shown)
    assert "min" in f["items[].qty"]  # other paths keep their stats


def test_nothing_is_computed_from_a_tagged_column_or_path(demo, shop):
    """A tagged column gets its name and type only (Postgres), a tagged path its types only (MongoDB, and
    every path under it): no min, max, counts, lengths or shapes, whatever the endpoint."""
    from amigo.engine.connections import connect_source
    from amigo.profile import mongodb, postgres

    with connect_source() as conn:
        found = postgres.profile_schemas(conn, ["legacy"], tagged=lambda t, c: (t, c) == ("legacy.orders", "placed_at"))
    placed = column(tables({"tables": found})["legacy.orders"], "placed_at")
    assert set(placed) <= {"name", "type", "nullable", "sensitive"} and placed["sensitive"] is True
    assert "min" in column(tables({"tables": found})["legacy.orders"], "id")  # untagged columns keep theirs
    db = shop
    found = mongodb.profile_database(db, tagged=lambda c, p: profile.is_tagged({(c, "items")}, c, p))
    fields = {p: f for coll in found for p, f in coll["fields"].items()}
    tagged = {p: f for p, f in fields.items() if p == "items" or p.startswith(("items.", "items[]"))}
    assert tagged and all(set(f) == {"types", "sensitive"} for f in tagged.values())
    assert any("min" in f or "length" in f for p, f in fields.items() if p not in tagged)


def test_build_profile_reads_mongodb_through_the_read_only_connector(shop, monkeypatch):
    from amigo.connectors.mongodb import MongoSource

    class Client:
        def __getitem__(self, name):
            return shop.client[name]

        def close(self):
            pass

    monkeypatch.setenv("SOURCE_MONGODB_URI", "mongodb://in-memory")
    monkeypatch.setattr(MongoSource, "client_factory", staticmethod(lambda uri: Client()))
    p = profile.build_profile(profile.ProfileSource("mongodb", database="shop"))
    assert p["source"] == {"kind": "mongodb", "database": "shop"} and p["name"] == "mongodb-shop"
    assert [t["name"] for t in p["tables"]] == ["orders"]


# ------------------------------------------------------------------ storage, CLI and API

def test_profiles_are_saved_with_the_project(tmp_path, demo):
    path = profile.save(demo, tmp_path)
    assert path == tmp_path / "postgres-legacy.json"
    assert profile.load("postgres-legacy", tmp_path) == json.loads(json.dumps(demo, default=str))
    assert profile.load(None, tmp_path)["name"] == "postgres-legacy"
    assert profile.saved(tmp_path) == ["postgres-legacy"]
    with pytest.raises(profile.ProfileError):
        profile.load("../etc/passwd", tmp_path)


@pytest.fixture
def api(tmp_path):
    configs = tmp_path / "configs"
    configs.mkdir()
    for name in ("demo.toml", "models.toml"):
        (configs / name).write_text((REPO / "configs" / name).read_text().replace('"../seed/', f'"{REPO}/seed/'))
    app = create_app(state_db=tmp_path / "state.sqlite", models_path=configs / "models.toml",
                     configs_dir=configs, tasks_dir=REPO / "tasks", ui_dist=tmp_path / "no-ui")
    auth = app.state.auth
    for user, roles in (("ada", ["admin"]), ("oscar", ["operator"]), ("vera", ["viewer"])):
        auth.create_user(user, "correct horse battery", roles)
    client = TestClient(app)
    headers = {u: {"Authorization": f"Bearer {auth.create_token(u, 'test')}"} for u in ("ada", "oscar", "vera")}
    return client, headers, app, tmp_path


def test_api_profiles_the_source_and_audits_it(api):
    client, h, app, tmp = api
    assert client.get("/api/profile", headers=h["vera"]).status_code == 404
    assert client.post("/api/profile", json={}, headers=h["vera"]).status_code == 403
    r = client.post("/api/profile", json={"config": "demo"}, headers=h["oscar"])
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "postgres-legacy" and r.json()["raw_values"] is False
    assert (tmp / "profiles" / "postgres-legacy.json").is_file()
    got = client.get("/api/profile", headers=h["vera"]).json()
    assert got["saved"] == ["postgres-legacy"] and got["profile"]["name"] == "postgres-legacy"
    audit = [a for a in app.state.store.audit() if a["action"] == "profiled"]
    assert audit and audit[0]["user"] == "oscar" and audit[0]["role"] == "operator"
    assert client.post("/api/profile", json={"schemas": ["x; drop"]}, headers=h["oscar"]).status_code == 400


def test_api_top_values_follow_the_admin_setting_and_skip_tagged_columns(api):
    client, h, app, _ = api
    headers = h["ada"] | {"X-Amigo-Request": "1"}
    assert client.put("/api/admin/settings", json={"profile_top_values": True}, headers=headers).status_code == 200
    p = client.post("/api/profile", json={"config": "demo"}, headers=h["oscar"]).json()
    assert p["raw_values"] is True
    orders = tables(p)["legacy.orders"]
    assert "top_values" in column(orders, "status")
    customers = tables(p)["legacy.customers"]
    assert not any("top_values" in c for c in customers["columns"] if c["name"] in ("email", "phone", "full_name"))
    changes = [a for a in app.state.store.audit() if a["action"] == "settings_changed"]
    assert changes and "profile_top_values" in json.dumps(changes[0])


def test_the_profiler_reads_only_through_read_only_logins():
    """amigo/profile/ opens the source as amigo_reader (connect_source) or the read-only MongoDB URI, and
    never touches landing tables, a destination, or a writer."""
    code = "\n".join(p.read_text() for p in (REPO / "amigo" / "profile").glob("*.py"))
    for forbidden in ("amigo_landing", "connect_writer", "connect_reader", "write_dsn", "staging_dsn",
                      "target_write_dsn", "TARGET_", "STAGING_", "MONGODB_ADMIN_URI", "insert_", "drop("):
        assert forbidden not in code, forbidden
    assert "connect_source" in code and "MongoSource.connect" in code


def test_cli_profile_writes_the_project_profile_and_audits(tmp_path):
    import os

    env = {**os.environ, "AMIGO_PROJECT": str(tmp_path), "AMIGO_STATE_DB": str(tmp_path / "state.sqlite")}
    r = subprocess.run(["uv", "run", "amigo", "profile", "--schema", "legacy"], cwd=REPO, env=env,
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert "2 tables of postgres-legacy" in r.stderr and "Saved to" in r.stderr
    saved = json.loads((tmp_path / "profiles" / "postgres-legacy.json").read_text())
    assert saved["raw_values"] is False
    r = subprocess.run(["uv", "run", "amigo", "admin", "settings", "--profile-top-values", "on"], cwd=REPO,
                       env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "profile-top-values: on" in r.stdout
    r = subprocess.run(["uv", "run", "amigo", "profile", "--schema", "legacy"], cwd=REPO, env=env,
                       capture_output=True, text=True, check=False)
    assert "top values included" in r.stderr
    from amigo.orchestrator.store import Store

    actions = [(a["action"], a["role"]) for a in Store(tmp_path / "state.sqlite").audit()]
    assert ("profiled", "operator") in actions and ("settings_changed", "admin") in actions
    r = subprocess.run(["uv", "run", "amigo", "profile", "--schema", "nope_no_schema"], cwd=REPO, env=env,
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "0 tables" in r.stderr
