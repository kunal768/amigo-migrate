-- PLANTED BUG 6: drops orphan orders without recording them in
-- amigo_meta.rejected_rows (an inner join to customers, no quarantine insert).
INSERT INTO app_next.orders (id, customer_id, amount_cents, status, placed_at)
SELECT
    o.id,
    o.customer_id,
    round(trim(o.amount)::numeric * 100)::bigint,
    (ARRAY['pending', 'paid', 'shipped', 'cancelled'])[o.status]::app_next.order_status,
    o.placed_at AT TIME ZONE 'America/New_York'
FROM amigo_landing.orders AS o
JOIN app_next.customers AS c ON c.id = o.customer_id
WHERE o.id >= :lo AND o.id < :hi;
