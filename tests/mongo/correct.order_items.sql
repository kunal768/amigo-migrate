-- The MongoDB demo: each element of doc->'items' -> one row of shop_next.order_items.
INSERT INTO shop_next.order_items (order_id, line, sku, qty, price_cents)
SELECT
    o._id,
    (i.ordinality - 1)::int,
    i.item ->> 'sku',
    trim(i.item ->> 'qty')::int,
    round(trim(i.item ->> 'price')::numeric * 100)::bigint
FROM amigo_landing.orders AS o
CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(o.doc -> 'items') = 'array' THEN o.doc -> 'items' ELSE '[]'::jsonb END
) WITH ORDINALITY AS i(item, ordinality)
WHERE o._id >= :lo AND o._id < :hi;
