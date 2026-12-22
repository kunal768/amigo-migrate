Migrate the shop's MongoDB `orders` collection into two Postgres tables.

Each document is landed, one row per document, in `amigo_landing.orders`
with two columns: `_id` (bigint, the document's `_id`) and `doc` (jsonb, the
whole document). Dates in `doc` are ISO 8601 strings in UTC. For each target
table, write one SQL statement that reads one chunk of
`amigo_landing.orders` and inserts into `shop_next.<table>`. Restrict it to
exactly `_id >= :lo AND _id < :hi`.

The documents are not uniform: a field can be missing, null, or of a
different type from one document to the next. Every rule below is checked.

orders (one row per document)
- `id` is the document's `_id`.
- `customer_name` is `customer.name`; NULL when `customer` or its `name` is
  missing.
- `customer_email` is `customer.email`, unchanged. Missing, null and an empty
  string all count as no email.
- `status` is the `status` string, unchanged; NULL when missing.
- `placed_at` is `placed_at`, an instant. It is either a date or an ISO 8601
  string with a zone (`Z` or `+00:00`). Never NULL.
- `total_cents` is `total` in whole cents, exactly. `total` is a number or a
  string that may have spaces around it ("  7.00 ") or one decimal place
  ("12.5"). It never has more than two decimal places.

order_items (one row per element of `items`)
- A document with no `items`, or an empty list, has no rows here.
- `order_id` is the document's `_id`; `line` is the element's position in
  `items`, starting at 0.
- `sku` is the element's `sku` as text; it is sometimes a number (12345
  becomes "12345").
- `qty` is the element's `qty` as an integer; it is a number or a string of
  digits.
- `price_cents` is the element's `price` in whole cents, exactly; like
  `total`, it is a number or a string.

Fields that no column uses (`tags`, `shipping` and anything else) are
ignored.
