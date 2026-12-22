"""A quarantine rule that comes out NULL for some rows, shared by the Python and Go checker tests.

The demo's orders rule gets a second clause that compares the customer's email, which is NULL for
some customers: `... OR (customer's email) LIKE '%@test.invalid'`. For an order whose customer has a
NULL email that clause is NULL, so the whole rule is NULL. Such a row must be loaded, as a transform's
WHERE clause reads the rule (docs/config.md). No email in the seed ends in @test.invalid, so the rows to
quarantine are still exactly the orphans.
"""

from pathlib import Path

from amigo import settings
from tests.conftest import BUGS

DEMO = settings.REPO_ROOT / "configs" / "demo.toml"
ORPHAN = "NOT EXISTS (SELECT 1 FROM legacy.customers c WHERE c.id = s.customer_id)"
NULL_RULE = (ORPHAN + " OR (SELECT c.email FROM legacy.customers c WHERE c.id = s.customer_id)"
             " LIKE '%@test.invalid'")

# Treats a NULL rule as "quarantine": also sets aside the orders of customers without an email.
QUARANTINES_NULL_RULE_ROWS = """
WITH chunk AS (
    SELECT o.*,
           EXISTS (SELECT 1 FROM app_next.customers c WHERE c.id = o.customer_id) AS has_customer,
           EXISTS (SELECT 1 FROM app_next.customers c WHERE c.id = o.customer_id AND c.email IS NULL) AS no_email
    FROM amigo_landing.orders AS o
    WHERE o.id >= :lo AND o.id < :hi
),
quarantined AS (
    INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
    SELECT :run_id, 'orders', id::text, 'orphan_customer_id'
    FROM chunk WHERE NOT has_customer OR no_email
)
INSERT INTO app_next.orders (id, customer_id, amount_cents, status, placed_at)
SELECT id, customer_id, round(trim(amount)::numeric * 100)::bigint,
       (ARRAY['pending', 'paid', 'shipped', 'cancelled'])[status]::app_next.order_status,
       placed_at AT TIME ZONE 'America/New_York'
FROM chunk
WHERE has_customer AND NOT no_email;
"""


def write_config(folder: Path) -> Path:
    """configs/demo.toml with the NULL-prone rule, written to `folder` (DDL paths made absolute)."""
    text = DEMO.read_text()
    assert f'orphan_condition = "{ORPHAN}"' in text
    text = text.replace(f'orphan_condition = "{ORPHAN}"', f'orphan_condition = "{NULL_RULE}"')
    text = text.replace('"../seed/', f'"{settings.REPO_ROOT / "seed"}/')
    path = folder / "demo_null_rule.toml"
    path.write_text(text)
    return path


def bug_file(folder: Path) -> Path:
    path = folder / "null_rule_quarantined.orders.sql"
    path.write_text(QUARANTINES_NULL_RULE_ROWS)
    return path


def files(orders: Path | None = None) -> dict[str, Path]:
    return {"customers": BUGS / "correct.customers.sql", "orders": orders or BUGS / "correct.orders.sql"}
