"""Sample runs that load a parent table by reference (issue #8): only the parent rows that
the sampled child chunks point at are loaded, and the checker compares exactly those rows."""

import psycopg
import pytest

from amigo import settings
from amigo.checker.config import load_config
from amigo.engine.runner import load
from tests.test_engine import transforms

REPO = settings.REPO_ROOT
REFERENCED = 'sample = "referenced"\nreferenced_by = [{ table = "orders", column = "customer_id" }]'


def config(tmp_path, customers_sample: str = REFERENCED, extra: str = ""):
    text = (REPO / "configs" / "demo.toml").read_text().replace('"../seed/', f'"{REPO}/seed/')
    text = text.replace('sample = "full"     # parent: orders look customers up in app_next', customers_sample + extra, 1)
    path = tmp_path / "referenced.toml"
    path.write_text(text)
    return path


def staging(sql: str, params=()):
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        return conn.execute(sql, params).fetchall()


def test_only_the_referenced_customers_are_loaded_and_they_pass(tmp_path):
    summary = load(config(tmp_path), transforms(), db="staging", mode="sample")
    assert summary.status == "verified", summary.problems
    orders = staging("SELECT lo, hi FROM amigo_meta.chunks WHERE run_id = %s AND table_name = 'orders' ORDER BY seq",
                     (summary.run_id,))
    assert len(orders) == 3
    ranges = " OR ".join(f"(o.id >= {lo} AND o.id < {hi})" for lo, hi in orders)
    with psycopg.connect(settings.source_dsn()) as src:
        expected = src.execute(f"SELECT count(DISTINCT c.id) FROM legacy.customers c JOIN legacy.orders o "
                               f"ON o.customer_id = c.id WHERE {ranges}").fetchone()[0]
        all_customers = src.execute("SELECT count(*) FROM legacy.customers").fetchone()[0]
    loaded = staging("SELECT count(*) FROM app_next.customers")[0][0]
    assert loaded == expected and 0 < loaded <= all_customers
    # The run keeps the filter in its stored config, so a resume and the checks use the same rows.
    stored = staging("SELECT config_json FROM amigo_meta.runs WHERE run_id = %s", (summary.run_id,))[0][0]
    customers = next(t for t in stored["tables"] if t["name"] == "customers")
    assert customers["source_filter"].startswith('s."id" IN (SELECT c."customer_id" FROM "legacy"."orders" AS c')


def test_a_bug_in_the_referenced_parent_rows_is_still_caught(tmp_path):
    summary = load(config(tmp_path), transforms(customers="bug3_created_at_as_utc.customers.sql"), db="staging",
                   mode="sample")
    assert summary.status == "failed"
    assert any(p.table == "customers" and "customers.content_hash" in p.failed_checks for p in summary.problems)


@pytest.mark.parametrize("sample,extra,message", [
    ('sample = "referenced"', "", "needs referenced_by"),
    ('sample = "full"', '\nreferenced_by = [{ table = "orders", column = "customer_id" }]', "only used with"),
    (REFERENCED.replace('"orders"', '"invoices"'), "", "isn't another table here"),
    (REFERENCED.replace('"orders"', '"customers"'), "", "isn't another table here"),
    (REFERENCED, '\nsource_filter = "true"', "set by the engine"),
])
def test_bad_reference_settings_are_refused(tmp_path, sample, extra, message):
    with pytest.raises(ValueError, match=message):
        load_config(config(tmp_path, sample, extra))


def test_the_child_must_be_sampled_by_edges(tmp_path):
    path = config(tmp_path)
    path.write_text(path.read_text().replace('sample = "edges"    # child', 'sample = "full"    # child', 1))
    with pytest.raises(ValueError, match='must use sample = "edges"'):
        load_config(path)
