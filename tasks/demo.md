Migrate the legacy schema to the new application schema.

For each target table, write one SQL statement that reads one chunk of rows
from `amigo_landing.<source table>` (same columns as the legacy table) and
inserts the converted rows into `app_next.<target table>`. Restrict the chunk
with `id >= :lo AND id < :hi` on the source key. Tables are loaded in this
order: customers, then orders.

What the data means:
- `legacy.customers.full_name` holds the whole name. Put the first word in
  `first_name` and the rest in `last_name` (NULL when there is no rest).
- `email` and `phone` are copied as they are.
- Legacy timestamps are wall-clock times in America/New_York, stored without a
  zone. The target stores absolute instants (timestamptz).
- `legacy.orders.amount` is a dollar amount stored as text, sometimes with
  spaces or one decimal place. The target stores whole cents.
- `legacy.orders.status` codes: 1 = pending, 2 = paid, 3 = shipped,
  4 = cancelled.
- Some orders reference a customer that does not exist. Do not load them and
  do not silently drop them: record each one in `amigo_meta.rejected_rows`
  (`run_id`, `table_name`, `source_key`, `reason`) with `run_id = :run_id`,
  `table_name = 'orders'`, `source_key = id::text`,
  `reason = 'orphan_customer_id'`, in the same statement as the insert
  (a data-modifying CTE). A customer exists if it is in `app_next.customers`.
