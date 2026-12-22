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
SELECT p.payment_id, p.customer_id, p.staff_id, p.rental_id, (p.amount * 100)::integer, p.payment_date
FROM chunk p
WHERE EXISTS (SELECT 1 FROM pagila_app_next.customers c WHERE c.customer_id = p.customer_id);
