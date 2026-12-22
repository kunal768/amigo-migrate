-- Planted bug: only the first item of each order is loaded.
INSERT INTO shop_next.order_items (order_id, line, sku, qty, price_cents)
SELECT o._id, 0, o.doc #>> '{items,0,sku}', trim(o.doc #>> '{items,0,qty}')::int,
       round(trim(o.doc #>> '{items,0,price}')::numeric * 100)::bigint
FROM amigo_landing.orders AS o
WHERE o._id >= :lo AND o._id < :hi AND jsonb_array_length(COALESCE(o.doc -> 'items', '[]')) > 0;
