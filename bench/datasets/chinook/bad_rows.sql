-- Planted bad rows for MigrationBench. Chinook v1.4.5 is clean; these changes give each rule in
-- bench/reference/chinook/config.toml a case to catch. Run once, as postgres, after loading Chinook
-- into the schema `chinook`.
BEGIN;

-- 3 customers lost their email (NULL, not ''): upstream email is NOT NULL.
ALTER TABLE chinook.customer ALTER COLUMN email DROP NOT NULL;
UPDATE chinook.customer SET email = NULL WHERE customer_id IN (7, 23, 41);

-- 4 emails typed with capitals or stray spaces (same addresses otherwise).
UPDATE chinook.customer SET email = initcap(email)          WHERE customer_id = 1;
UPDATE chinook.customer SET email = '  ' || email           WHERE customer_id = 3;
UPDATE chinook.customer SET email = upper(email) || ' '     WHERE customer_id = 4;
UPDATE chinook.customer SET email = ' ' || initcap(email) || ' ' WHERE customer_id = 33;

-- 2 tracks with no genre (genre_id is nullable upstream, but every track has one).
UPDATE chinook.track SET genre_id = NULL WHERE track_id IN (1, 2000);

-- 3 orphan invoices: their customers (9001, 9002) don't exist. Each has lines.
ALTER TABLE chinook.invoice DROP CONSTRAINT invoice_customer_id_fkey;
INSERT INTO chinook.invoice (invoice_id, customer_id, invoice_date, billing_address, billing_city,
                             billing_state, billing_country, billing_postal_code, total) VALUES
  (413, 9001, '2025-12-01', '1 Nowhere Road', 'Lisbon', NULL, 'Portugal', '1000-001', 1.98),
  (414, 9001, '2025-12-08', '1 Nowhere Road', 'Lisbon', NULL, 'Portugal', '1000-001', 0.99),
  (415, 9002, '2025-12-15', '9 Missing Street', 'Oslo', NULL, 'Norway', '0150', 3.96);

-- Their 7 lines, and 2 more lines whose invoice (9999) doesn't exist at all.
ALTER TABLE chinook.invoice_line DROP CONSTRAINT invoice_line_invoice_id_fkey;
INSERT INTO chinook.invoice_line (invoice_line_id, invoice_id, track_id, unit_price, quantity) VALUES
  (2241, 413, 10, 0.99, 1), (2242, 413, 11, 0.99, 1),
  (2243, 414, 12, 0.99, 1),
  (2244, 415, 13, 0.99, 1), (2245, 415, 14, 0.99, 1), (2246, 415, 15, 0.99, 1), (2247, 415, 16, 0.99, 1),
  (2248, 9999, 17, 0.99, 1), (2249, 9999, 18, 1.99, 2);

COMMIT;
