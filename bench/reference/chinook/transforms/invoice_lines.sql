WITH chunk AS (
    SELECT * FROM amigo_landing.invoice_line
    WHERE invoice_line_id >= :lo AND invoice_line_id < :hi
), rejected AS (
    INSERT INTO amigo_meta.rejected_rows (run_id, table_name, source_key, reason)
    SELECT :run_id, 'invoice_lines', l.invoice_line_id::text, 'orphan_invoice_id'
    FROM chunk l
    WHERE NOT EXISTS (SELECT 1 FROM chinook_app_next.invoices i WHERE i.invoice_id = l.invoice_id)
)
INSERT INTO chinook_app_next.invoice_lines (invoice_line_id, invoice_id, track_id, unit_price_cents, quantity)
SELECT l.invoice_line_id, l.invoice_id, l.track_id, (l.unit_price * 100)::integer, l.quantity
FROM chunk l
WHERE EXISTS (SELECT 1 FROM chinook_app_next.invoices i WHERE i.invoice_id = l.invoice_id);
