"""Seed the MongoDB demo: shop.orders, synthetic orders with nested items, missing fields and mixed types.

Deterministic: the same scale gives the same documents. Mixed on purpose, because real document data is:
  - _id is an integer, with gaps
  - customer is sometimes missing; customer.email is missing, null, "" or a string
  - status is sometimes missing
  - placed_at is a BSON date, or an ISO 8601 string (with "Z" or "+00:00")
  - total is a double, or a string with spaces ("  7.00 ") or one decimal ("12.5")
  - items is missing, empty, or a list; an item's qty is an int or a digit string, its price a double or a
    string, its sku a string or a number
  - some documents carry fields no target column uses (tags, notes, a nested shipping object)

  uv run python scripts/seed_mongo.py              # MONGODB_ADMIN_URI (a user that can write), database shop
  AMIGO_SEED_SCALE=0.1 uv run python scripts/seed_mongo.py
"""

import datetime as dt
import os
import random
import sys

DATABASE = "shop"
COLLECTION = "orders"
BASE = 2000  # documents at scale 1
FIRST = ["Ana", "José", "Mary", "Wei", "Olu", "Zoë", "Liam", "Sofía", "Kenji", "Aarav"]
LAST = ["López", "O'Brien", "Chen", "Adeyemi", "Müller", "Smith", "García Márquez", "Nakamura"]


def documents(scale: float = 1.0) -> list[dict]:
    rng = random.Random(20261222)
    n = max(50, int(BASE * scale))
    docs, _id = [], 1000
    start = dt.datetime(2025, 1, 1, tzinfo=dt.UTC)
    for i in range(n):
        _id += 1 + (rng.random() < 0.05) * rng.randint(1, 40)  # gaps
        doc: dict = {"_id": _id}
        if rng.random() > 0.03:
            customer = {"name": f"{rng.choice(FIRST)} {rng.choice(LAST)}"}
            email = rng.random()
            if email < 0.7:
                customer["email"] = f"user{_id}@example.test"
            elif email < 0.8:
                customer["email"] = ""
            elif email < 0.9:
                customer["email"] = None
            doc["customer"] = customer
        if rng.random() > 0.05:
            doc["status"] = rng.choice(["new", "paid", "shipped", "cancelled"])
        placed = start + dt.timedelta(minutes=rng.randint(0, 525_600), seconds=rng.randint(0, 59),
                                      microseconds=rng.choice([0, 0, 0, 123_000, 999_999]))
        kind = rng.random()
        if kind < 0.7:
            doc["placed_at"] = placed
        elif kind < 0.85:
            doc["placed_at"] = placed.isoformat().replace("+00:00", "Z")
        else:
            doc["placed_at"] = placed.isoformat()
        items = []
        if rng.random() > 0.08:
            for _ in range(rng.randint(0, 4)):
                price = rng.randint(1, 50_000) / 100
                items.append({
                    "sku": rng.choice([f"SKU-{rng.randint(1, 999):03d}", rng.randint(10_000, 99_999)]),
                    "qty": rng.choice([rng.randint(1, 5), str(rng.randint(1, 5))]),
                    "price": rng.choice([price, f"{price:.2f}", f"{price:.1f}" if price * 10 == int(price * 10) else price]),
                })
            doc["items"] = items
        total = sum(int(_num(it["qty"])) * _num(it["price"]) for it in items) if items else rng.randint(0, 9999) / 100
        total = round(total, 2)
        doc["total"] = rng.choice([total, f"  {total:.2f} ", str(total)])
        if rng.random() < 0.3:
            doc["tags"] = rng.sample(["gift", "rush", "bulk", "promo"], rng.randint(1, 2))
        if rng.random() < 0.2:
            doc["shipping"] = {"method": rng.choice(["ground", "air"]), "address": {"country": "US"}}
        docs.append(doc)
    return docs


def _num(v) -> float:
    return float(str(v).strip())


def seed(db, scale: float) -> int:
    db[COLLECTION].drop()
    docs = documents(scale)
    db[COLLECTION].insert_many(docs)
    return len(docs)


def main() -> int:
    import pymongo

    # Amigo's own login (SOURCE_MONGODB_URI) can only read, so the seed writes as the admin user.
    uri = os.environ.get("MONGODB_ADMIN_URI", "mongodb://amigo_admin:amigo_admin@localhost:27017/?authSource=admin")
    scale = float(os.environ.get("AMIGO_SEED_SCALE", "1"))
    client = pymongo.MongoClient(uri, tz_aware=True)
    n = seed(client[DATABASE], scale)
    print(f"seeded {n} documents into {DATABASE}.{COLLECTION}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
