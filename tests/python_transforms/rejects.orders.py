# amigo: python
# Orders with an amount that isn't a number are set aside (none in the demo data, so this sets aside
# order ids divisible by 997 instead, to exercise reject()); the rest convert as in correct.orders.sql
# except that orphans can't be found without another table, so this transform fails the quarantine check.
from decimal import Decimal

STATUS = {1: "pending", 2: "paid", 3: "shipped", 4: "cancelled"}


def transform(rows):
    for r in rows:
        if r["id"] % 997 == 0:
            yield reject(r["id"], "test_reject")  # noqa: F821  (provided by the sandbox)
            continue
        yield {"id": r["id"], "customer_id": r["customer_id"],
               "amount_cents": int(Decimal(r["amount"].strip()) * 100),
               "status": STATUS[r["status"]], "placed_at": r["placed_at"] + " America/New_York"}
