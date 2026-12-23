-- Planted bad rows for MigrationBench (first used in docs/findings/real-data-test-2026-12.md).
--
-- Pagila v3.1.0 is clean: no orphan payments, no NULL emails, no return before
-- its rental. These 17 changes give each rule in bench/reference/pagila/config.toml a case to
-- catch. Run once, as postgres, after loading Pagila into the schema `pagila`.
BEGIN;

-- 3 customers lost their email (NULL, not '').
UPDATE pagila.customer SET email = NULL WHERE customer_id IN (5, 50, 500);

-- 4 customers lost their address: the address row was deleted upstream.
ALTER TABLE pagila.customer DROP CONSTRAINT customer_address_id_fkey;
ALTER TABLE pagila.customer ALTER COLUMN address_id DROP NOT NULL;
UPDATE pagila.customer SET address_id = NULL WHERE customer_id IN (10, 100, 200, 300);

-- 6 orphan payments: their customers (9001-9003) don't exist.
DO $$
DECLARE p regclass;
BEGIN
  FOR p IN SELECT inhrelid::regclass FROM pg_inherits WHERE inhparent = 'pagila.payment'::regclass LOOP
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT IF EXISTS %I', p,
                   split_part(p::text, '.', 2) || '_customer_id_fkey');
  END LOOP;
END $$;
INSERT INTO pagila.payment (payment_id, customer_id, staff_id, rental_id, amount, payment_date) VALUES
  (32099, 9001, 1, 1001, 4.99, '2022-03-01 10:00:00+00'),
  (32100, 9001, 1, 1002, 2.99, '2022-03-02 11:30:00+00'),
  (32101, 9002, 2, 1003, 0.99, '2022-04-15 09:15:00+00'),
  (32102, 9002, 2, 1004, 7.99, '2022-05-20 18:45:00+00'),
  (32103, 9003, 1, 1005, 5.99, '2022-06-01 00:00:00+00'),
  (32104, 9003, 2, 1006, 3.99, '2022-07-04 23:59:59+00');

-- 4 rentals whose return is recorded before the rental (clock or entry errors).
UPDATE pagila.rental SET return_date = rental_date - interval '2 days'
WHERE rental_id IN (2000, 4000, 8000, 12000);

COMMIT;
