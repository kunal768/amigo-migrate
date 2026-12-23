"""Build the MongoDB collection pagila.customers from the Pagila source schema (bench/datasets/pagila).

One document per customer: an integer _id (customer_id), the address nested as an object, and the
customer's payments embedded as an array, in payment_date order. Orphan payments (customers 9001-9003)
have no document to go in, so they are left out. Messy on purpose, as real collections are:
  - customers 5, 50, 500 have no email field (NULL in the source)
  - customers 10, 100, 200, 300 have no address field (no address in the source)
  - customers 7 and 70: every payment amount is a string ("4.99"), the first one padded (" 3.99 ")
  - customers 13 and 130: payments is an empty array (their payments are left out)
Emails are stored lowercased, names in capitals as in Pagila, and amounts as doubles otherwise.

Streams both queries in customer_id order and inserts in batches, so no table is held in memory.

    uv run python bench/datasets/pagila-mongo/build.py   # SOURCE_DSN (read-only) and MONGODB_ADMIN_URI
"""

import datetime as dt
import os

import psycopg
from pymongo import MongoClient

STRING_AMOUNTS = {7, 70}
EMPTY_PAYMENTS = {13, 130}
BATCH = 100

CUSTOMERS = """
    SELECT c.customer_id, c.store_id, c.first_name, c.last_name, lower(c.email), c.active = 1,
           c.create_date, a.address, a.district, NULLIF(a.postal_code, ''), ci.city, co.country
    FROM pagila.customer c
    LEFT JOIN pagila.address a ON a.address_id = c.address_id
    LEFT JOIN pagila.city ci ON ci.city_id = a.city_id
    LEFT JOIN pagila.country co ON co.country_id = ci.country_id
    ORDER BY c.customer_id"""
PAYMENTS = """
    SELECT customer_id, payment_id, staff_id, rental_id, amount, payment_date
    FROM pagila.payment ORDER BY customer_id, payment_date, payment_id"""


def document(row: tuple, pays: list[dict]) -> dict:
    cid, store, first, last, email, active, created, line1, district, postal, city, country = row
    doc: dict = {"_id": cid, "store_id": store, "first_name": first, "last_name": last}
    if email is not None:
        doc["email"] = email
    doc["active"] = active
    doc["created_at"] = dt.datetime.combine(created, dt.time(), dt.UTC)
    if line1 is not None:
        doc["address"] = {"line1": line1, "district": district, "postal_code": postal, "city": city,
                          "country": country}
    if cid in EMPTY_PAYMENTS:
        pays = []
    if cid in STRING_AMOUNTS:
        for i, p in enumerate(pays):
            p["amount"] = f" {p['amount']:.2f} " if i == 0 else f"{p['amount']:.2f}"
    doc["payments"] = pays
    return doc


def documents(conn: psycopg.Connection):
    """Yield one document per customer, merging the two streams on customer_id."""
    payments = conn.cursor(name="payments")
    payments.execute(PAYMENTS)
    pending = next(payments, None)
    for row in conn.cursor(name="customers").execute(CUSTOMERS):
        cid, pays = row[0], []
        while pending is not None and pending[0] <= cid:
            if pending[0] == cid:  # payments of customers with no row (orphans) are skipped
                _, pid, staff, rental, amount, paid = pending
                pays.append({"payment_id": pid, "staff_id": staff, "rental_id": rental,
                             "amount": float(amount), "paid_at": paid})
            pending = next(payments, None)
        yield document(row, pays)


def main() -> None:
    client = MongoClient(os.environ["MONGODB_ADMIN_URI"])
    coll = client["pagila"]["customers"]
    coll.drop()
    n_docs = n_pay = 0
    batch: list[dict] = []
    with psycopg.connect(os.environ["SOURCE_DSN"]) as conn, conn.transaction():
        for doc in documents(conn):
            batch.append(doc)
            n_docs, n_pay = n_docs + 1, n_pay + len(doc["payments"])
            if len(batch) == BATCH:
                coll.insert_many(batch)
                batch = []
    if batch:
        coll.insert_many(batch)
    print(f"pagila.customers: {n_docs} documents, {n_pay} embedded payments")


if __name__ == "__main__":
    main()
