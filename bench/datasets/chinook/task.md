Migrate the Chinook music-store schema (`chinook`) to the new application schema.

For each target table, write one SQL statement that reads one chunk of rows
from `amigo_landing.<source table>` (same columns as the source table) and
inserts the converted rows into `chinook_app_next.<target table>`.

| Target table | Source table | Key |
| --- | --- | --- |
| genres | `amigo_landing.genre` | `genre_id` |
| artists | `amigo_landing.artist` | `artist_id` |
| albums | `amigo_landing.album` | `album_id` |
| tracks | `amigo_landing.track` | `track_id` |
| customers | `amigo_landing.customer` | `customer_id` |
| invoices | `amigo_landing.invoice` | `invoice_id` |
| invoice_lines | `amigo_landing.invoice_line` | `invoice_line_id` |

Tables are loaded in this order: genres, artists, albums, tracks, customers,
invoices, invoice_lines. Each table is fully loaded before the next one starts,
so a statement may look rows up in the `chinook_app_next` tables loaded before
it. The landing schema only ever holds the current chunk of the current table.

Every rule below is checked, chunk by chunk and for the whole table.

General
- Use only the columns that the landing tables and target tables really
  have (see the schemas). When a rule says a column is copied, select it
  as it is: don't look it up anywhere.
- Never use `ON CONFLICT`: a duplicate key must fail, not be skipped.
- Money is stored in whole cents: a source price or total in dollars
  (numeric, two decimal places) becomes an integer number of cents, exactly:
  0.99 dollars is 99 cents.

Chunks
- Restrict each statement to exactly `<key> >= :lo AND <key> < :hi` on the
  table's key: the lower bound is inclusive, the upper bound exclusive. Each
  chunk is checked on its own, so a row skipped or duplicated at a boundary
  fails.
- Every source row must end up in the target exactly once, or (for invoices
  and invoice lines) in quarantine exactly once. Keep each row's key value.

Genres, artists, albums
- Every column is copied unchanged.

Tracks
- `track_id`, `name`, `album_id`, `composer` are copied. `duration_ms` is
  `milliseconds`, `size_bytes` is `bytes`, both unchanged.
- `unit_price_cents` is `unit_price` in cents.
- `genre` is the name of the track's genre in `chinook_app_next.genres`. Some
  tracks have no genre (NULL `genre_id`): they must still be loaded, with a
  NULL `genre`. Use an outer join.

Customers
- `customer_id`, `first_name`, `last_name`, `company`, `phone`, `city`,
  `country`, `support_rep_id` are copied unchanged.
- `email` has stray spaces and capitals in some rows. Store it with
  `lower(btrim(email))`. A NULL email stays NULL: never turn it into an empty
  string.

Invoices
- `invoice_id`, `customer_id`, `billing_country` are copied.
- `invoiced_at` is the source `invoice_date`, a `timestamp` without a zone
  that holds UTC time: `invoice_date AT TIME ZONE 'UTC'`.
- `total_cents` is `total` in cents.
- Orphan invoices (quarantine): an invoice whose `customer_id` matches no row
  in `chinook_app_next.customers`, which is fully loaded before any invoice
  chunk runs. Orphans must not be loaded into `chinook_app_next.invoices`, and
  must not be silently dropped. Record each one in `amigo_meta.rejected_rows`
  (`run_id`, `table_name`, `source_key`, `reason`) with `run_id = :run_id`,
  `table_name = 'invoices'`, `source_key = invoice_id::text`,
  `reason = 'orphan_customer_id'`, in the same statement as the insert (a
  data-modifying CTE). Every other invoice must be loaded. The shape:

      WITH chunk AS (
        SELECT * FROM amigo_landing.invoice
        WHERE invoice_id >= :lo AND invoice_id < :hi
      ), rejected AS (
        INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
        SELECT :run_id, 'invoices', i.invoice_id::text, 'orphan_customer_id'
        FROM chunk i
        WHERE NOT EXISTS (SELECT 1 FROM chinook_app_next.customers c WHERE c.customer_id = i.customer_id)
      )
      INSERT INTO chinook_app_next.invoices (...)
      SELECT ... FROM chunk i
      WHERE EXISTS (SELECT 1 FROM chinook_app_next.customers c WHERE c.customer_id = i.customer_id);

Invoice lines
- `invoice_line_id`, `invoice_id`, `track_id`, `quantity` are copied.
  `unit_price_cents` is `unit_price` in cents.
- A line whose invoice is not in `chinook_app_next.invoices` (the invoice
  doesn't exist, or was quarantined as an orphan) must not be loaded, and must
  not be silently dropped: record it in `amigo_meta.rejected_rows` with
  `table_name = 'invoice_lines'`, `source_key = invoice_line_id::text`,
  `reason = 'orphan_invoice_id'`, in the same statement as the insert. Use
  the same shape as for invoices.

After the load, foreign keys are added and validated: `albums.artist_id`,
`tracks.album_id`, `invoices.customer_id`, `invoice_lines.invoice_id` and
`invoice_lines.track_id` must each point at an existing row.
