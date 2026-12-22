-- The MongoDB demo: amigo_landing.orders (one jsonb document per row) -> shop_next.orders.
INSERT INTO shop_next.orders (id, customer_name, customer_email, status, placed_at, total_cents)
SELECT
    o._id,
    o.doc #>> '{customer,name}',
    NULLIF(o.doc #>> '{customer,email}', ''),
    o.doc ->> 'status',
    (o.doc ->> 'placed_at')::timestamptz,
    round(trim(o.doc ->> 'total')::numeric * 100)::bigint
FROM amigo_landing.orders AS o
WHERE o._id >= :lo AND o._id < :hi;
