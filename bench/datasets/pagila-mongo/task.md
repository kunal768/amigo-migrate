Migrate the MongoDB collection `customers` (database `pagila`) into two
Postgres tables, `customers` and `payments`.

Each document is landed, one row per document, in `amigo_landing.customers`
with two columns: `_id` (bigint, the document's `_id`, which is the customer
id) and `doc` (jsonb, the whole document). Dates in `doc` are ISO 8601
strings in UTC. For each target table, write one SQL statement that reads one
chunk of `amigo_landing.customers` and inserts into
`pagila_mongo_app_next.<table>`. Restrict it to exactly `_id >= :lo AND _id < :hi`.
Tables are loaded in this order: customers, then payments.

The documents are not uniform: a field can be missing, or of a different type
from one document to the next. Every rule below is checked, chunk by chunk
and for the whole table.

customers (one row per document)
- `customer_id` is the document's `_id`. `store_id` is `store_id`.
- `first_name` and `last_name` are stored in the document in capitals
  ("MARY"). Store them with PostgreSQL's `initcap()`: "Mary".
- `email` is `email`, unchanged. Some documents have no `email` field: then
  `email` is NULL, never an empty string.
- `active` is the boolean `active`.
- `created_at` is `created_at`, an instant (ISO 8601 string in UTC).
- `address_line1`, `postal_code`, `city` and `country` are `address.line1`,
  `address.postal_code`, `address.city` and `address.country`. Some
  documents have no `address` field: the customer is still loaded, with these
  four columns NULL.
- Every document becomes exactly one row.

payments (one row per element of `payments`)
- A document whose `payments` is an empty list has no rows here.
- `customer_id` is the document's `_id`; `position` is the element's
  position in `payments`, starting at 0.
- `payment_id`, `staff_id` and `rental_id` are the element's fields of the
  same names, as integers.
- `amount_cents` is the element's `amount` in whole cents, exactly: 4.99
  dollars is 499 cents. `amount` is usually a number, but sometimes a string,
  which may have spaces around it (" 3.99 "). It never has more than two
  decimal places.
- `paid_at` is the element's `paid_at`, an instant (ISO 8601 string in UTC).

After the load, a foreign key from `payments.customer_id` to
`customers.customer_id` is added and validated.

Fields that no column uses (`district` and anything else) are ignored.
