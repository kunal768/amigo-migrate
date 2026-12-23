Migrate the Pagila DVD-rental schema (`pagila`) to the new application schema.

For each target table, write one SQL statement that reads one chunk of rows
from `amigo_landing.<source table>` (same columns as the source table) and
inserts the converted rows into `pagila_app_next.<target table>`.

| Target table | Source table | Key |
| --- | --- | --- |
| countries | `amigo_landing.country` | `country_id` |
| cities | `amigo_landing.city` | `city_id` |
| addresses | `amigo_landing.address` | `address_id` |
| customers | `amigo_landing.customer` | `customer_id` |
| payments | `amigo_landing.payment` | `payment_id` |
| rentals | `amigo_landing.rental` | `rental_id` |

Tables are loaded in this order: countries, cities, addresses, customers,
payments, rentals. Each table is fully loaded before the next one starts, so a
statement may look rows up in the `pagila_app_next` tables loaded before it. The
landing schema only ever holds the current chunk of the current table.

Every rule below is checked, chunk by chunk and for the whole table.

General
- Use only the columns that the landing tables and target tables really
  have (see the schemas). When a rule says a column is copied, select it
  as it is: don't look it up anywhere.
- Never use `ON CONFLICT`: a duplicate key must fail, not be skipped.

Chunks
- Restrict each statement to exactly `<key> >= :lo AND <key> < :hi` on the
  table's key: the lower bound is inclusive, the upper bound exclusive. Each
  chunk is checked on its own, so a row skipped or duplicated at a boundary
  fails.
- Every source row must end up in the target exactly once, or (for payments
  and rentals) in quarantine exactly once. Keep each row's key value.

Countries
- `name` is `country`, unchanged.

Cities
- `name` is `city`, unchanged. `country_id` is copied.

Addresses
- `line1` is `address`, unchanged. `district` and `city_id` are copied
  straight from `amigo_landing.address` (no lookup).
- `line2` is `address2`, `postal_code` is `postal_code`, `phone` is `phone`.
  An empty string in any of these three becomes NULL; any other value is
  copied unchanged.

Customers
- `customer_id`, `store_id`, `address_id` are copied. `address_id` may be NULL
  in the source: some customers have no address.
- `first_name` and `last_name` are stored in the source in capitals
  ("MARY", "SMITH"). Store them with PostgreSQL's `initcap()`: "Mary", "Smith".
- `email` is lowercased with `lower()`. A NULL email stays NULL: never turn it
  into an empty string.
- `active` is a boolean: true when the source `active` is 1, false otherwise.
  (Ignore the source column `activebool`.)
- `created_on` is the source `create_date`, unchanged.
- `address_line1`, `city` and `country` are copied in from the customer's
  address: `address_line1` is the address's `line1` from `pagila_app_next.addresses`,
  `city` is the name of that address's city in `pagila_app_next.cities`, `country` is
  the name of that city's country in `pagila_app_next.countries`.
- A customer with no address (NULL `address_id`) must still be loaded, with
  NULL `address_line1`, `city` and `country`. Use outer joins: an inner join
  would drop these customers. The shape:

      FROM amigo_landing.customer c
      LEFT JOIN pagila_app_next.addresses a ON a.address_id = c.address_id
      LEFT JOIN pagila_app_next.cities ci ON ci.city_id = a.city_id
      LEFT JOIN pagila_app_next.countries co ON co.country_id = ci.country_id

Payments
- `payment_id`, `customer_id`, `staff_id`, `rental_id` are copied.
- `amount` is a dollar amount (numeric, two decimal places). `amount_cents` is
  that amount in whole cents, exactly: 4.99 dollars is 499 cents.
- `paid_at` is the source `payment_date` (already timestamptz), unchanged.
- Orphan payments (quarantine): a payment whose `customer_id` matches no row
  in `pagila_app_next.customers`, which is fully loaded before any payment chunk
  runs. Orphans must not be loaded into `pagila_app_next.payments`, and must not be
  silently dropped. Record each one in `amigo_meta.rejected_rows` (`run_id`,
  `table_name`, `source_key`, `reason`) with `run_id = :run_id`,
  `table_name = 'payments'`, `source_key = payment_id::text`,
  `reason = 'orphan_customer_id'`, in the same statement as the insert (a
  data-modifying CTE). Every non-orphan payment must be loaded. The shape:

      WITH chunk AS (
        SELECT * FROM amigo_landing.payment
        WHERE payment_id >= :lo AND payment_id < :hi
      ), rejected AS (
        INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
        SELECT :run_id, 'payments', p.payment_id::text, 'orphan_customer_id'
        FROM chunk p
        WHERE NOT EXISTS (SELECT 1 FROM pagila_app_next.customers c WHERE c.customer_id = p.customer_id)
      )
      INSERT INTO pagila_app_next.payments (payment_id, customer_id, staff_id, rental_id, amount_cents, paid_at)
      SELECT ... FROM chunk p
      WHERE EXISTS (SELECT 1 FROM pagila_app_next.customers c WHERE c.customer_id = p.customer_id);

Rentals
- `rental_id`, `customer_id`, `inventory_id`, `staff_id` are copied.
- `rented_at` is `rental_date`, `returned_at` is `return_date` (NULL when the
  item hasn't come back), both unchanged.
- A rental whose `return_date` is earlier than its `rental_date` must not be
  loaded, and must not be silently dropped: record it in
  `amigo_meta.rejected_rows` with `run_id = :run_id`,
  `table_name = 'rentals'`, `source_key = rental_id::text`,
  `reason = 'return_before_rental'`, in the same statement as the insert (a
  data-modifying CTE). Every other rental, including those with a NULL
  `return_date`, must be loaded. Use the same shape as for payments, with
  the condition `return_date < rental_date` (and its negation, which must
  keep rentals whose `return_date` is NULL).

After the load, foreign keys are added and validated: `cities.country_id`,
`addresses.city_id`, `customers.address_id`, `payments.customer_id` and
`rentals.customer_id` must each point at an existing row.
