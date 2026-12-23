WITH chunk AS (
    SELECT * FROM amigo_landing.invoice
    WHERE invoice_id >= :lo AND invoice_id < :hi
), rejected AS (
    INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
    SELECT :run_id, 'invoices', i.invoice_id::text, 'orphan_customer_id'
    FROM chunk i
    WHERE NOT EXISTS (SELECT 1 FROM chinook_app_next.customers c WHERE c.customer_id = i.customer_id)
)
INSERT INTO chinook_app_next.invoices (invoice_id, customer_id, invoiced_at, billing_country, total_cents)
SELECT i.invoice_id, i.customer_id, i.invoice_date AT TIME ZONE 'UTC', i.billing_country, (i.total * 100)::integer
FROM chunk i
WHERE EXISTS (SELECT 1 FROM chinook_app_next.customers c WHERE c.customer_id = i.customer_id);
