-- Cross-table constraints. Unqualified names: run with search_path set to
-- the schema. The engine applies these during FINAL_CHECK, after the load and
-- after target_indexes.sql, in two steps:
--   1. ADD CONSTRAINT ... NOT VALID   (instant: only guards new writes)
--   2. VALIDATE CONSTRAINT            (scans existing rows; a failure here
--                                      is reported as a failed check)
ALTER TABLE orders
    ADD CONSTRAINT orders_customer_id_fkey
    FOREIGN KEY (customer_id) REFERENCES customers (id) NOT VALID;
ALTER TABLE orders VALIDATE CONSTRAINT orders_customer_id_fkey;
