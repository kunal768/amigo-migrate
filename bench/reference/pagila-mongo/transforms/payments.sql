INSERT INTO pagila_mongo_app_next.payments (payment_id, customer_id, position, staff_id, rental_id, amount_cents,
                                            paid_at)
SELECT (p.elem ->> 'payment_id')::bigint, c._id, (p.n - 1)::integer, (p.elem ->> 'staff_id')::integer,
       (p.elem ->> 'rental_id')::bigint, (btrim(p.elem ->> 'amount')::numeric * 100)::integer,
       (p.elem ->> 'paid_at')::timestamptz
FROM amigo_landing.customers c
CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.doc -> 'payments', '[]')) WITH ORDINALITY AS p (elem, n)
WHERE c._id >= :lo AND c._id < :hi;
