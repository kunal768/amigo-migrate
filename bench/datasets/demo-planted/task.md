Migrate the legacy schema to the new application schema.

For each target table, write one SQL statement that reads one chunk of rows
from `amigo_landing.<source table>` (same columns as the legacy table) and
inserts the converted rows into `app_next.<target table>`. Tables are loaded
in this order: customers, then orders.

Every rule below is checked, chunk by chunk and for the whole table.

Chunks
- Restrict each statement to exactly `id >= :lo AND id < :hi` on the source
  key: the lower bound is inclusive, the upper bound exclusive. Each chunk is
  checked on its own, so a row skipped or duplicated at a boundary fails.
- Every source row must end up in the target exactly once, or (for orders)
  in quarantine exactly once. Keep each row's `id`.

Customers
- `full_name` is split into `first_name` and `last_name` at the first space:
  - one word ("Madonna"): `first_name` = the word, `last_name` = NULL
    (an empty string is accepted too);
  - two words ("Mary O'Brien"): `first_name` = "Mary", `last_name` = "O'Brien";
  - three or more words ("José María García"): `first_name` = "José",
    `last_name` = everything after the first space, "María García".
  `first_name`, a space, and `last_name` joined back together must equal
  `full_name` exactly: keep every word, keep accents and case, do not trim
  or shorten anything (some names are 300 characters long).
- `first_name` must not be empty when `full_name` is not empty.
- `email` and `phone` are copied exactly as they are. NULL and an empty
  string count as the same thing; any other value, including one that is
  only whitespace, must be kept unchanged.
- `created_at` in the legacy table is a wall-clock time in America/New_York,
  stored without a zone. The target stores the absolute instant
  (timestamptz). Some times fall in a daylight-saving gap or overlap; they
  must be resolved the way PostgreSQL's `AT TIME ZONE 'America/New_York'`
  resolves them. `created_at` must never be NULL.

Orders
- `customer_id` is copied unchanged.
- `legacy.orders.amount` is a dollar amount stored as text, sometimes with
  surrounding spaces, one decimal place, or no decimal point (" 7.00 ",
  "12.5", "1000"). It never has more than two decimal places.
  `amount_cents` is that amount in whole cents, exactly: 12.5 dollars is
  1250 cents. Never round to whole dollars. `amount_cents` must never be
  NULL.
- `legacy.orders.status` codes map to the `order_status` enum:
  1 = pending, 2 = paid, 3 = shipped, 4 = cancelled.
- `placed_at` follows the same time-zone rule as `created_at`.

Orphan orders (quarantine)
- An orphan is an order whose `customer_id` matches no customer. A customer
  exists if it is in `app_next.customers`, which is fully loaded before any
  order chunk runs.
- Orphans must not be loaded into `app_next.orders`, and must not be silently
  dropped. Record each one in `amigo_meta.rejected_rows` (`run_id`,
  `table_name`, `source_key`, `reason`) with `run_id = :run_id`,
  `table_name = 'orders'`, `source_key = id::text`,
  `reason = 'orphan_customer_id'`, in the same statement as the insert
  (a data-modifying CTE). Every non-orphan order must be loaded.
- After the load, every `app_next.orders.customer_id` must exist in
  `app_next.customers` (a foreign key is added and validated).
