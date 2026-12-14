-- PLANTED BUG 7: chunk-boundary off-by-one. `id > :lo` instead of `id >= :lo`
-- skips the first row of every chunk. Invisible if run as one big chunk.
-- Orders whose customer is not in app_next.customers (loaded first, in FK
-- order) are quarantined in amigo_meta.rejected_rows, never dropped.
-- One statement: the data-modifying CTE writes the quarantine rows.
WITH chunk AS (
    SELECT o.*,
           EXISTS (SELECT 1 FROM app_next.customers c WHERE c.id = o.customer_id) AS has_customer
    FROM amigo_landing.orders AS o
    WHERE o.id > :lo AND o.id < :hi  -- BUG 7: should be >=
),
quarantined AS (
    INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
    SELECT :run_id, 'orders', id::text, 'orphan_customer_id'
    FROM chunk WHERE NOT has_customer
)
INSERT INTO app_next.orders (id, customer_id, amount_cents, status, placed_at)
SELECT
    id,
    customer_id,
    round(trim(amount)::numeric * 100)::bigint,
    (ARRAY['pending', 'paid', 'shipped', 'cancelled'])[status]::app_next.order_status,
    placed_at AT TIME ZONE 'America/New_York'
FROM chunk
WHERE has_customer;
