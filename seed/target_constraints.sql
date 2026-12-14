-- Cross-table constraints, kept separate from target_schema.sql so a bulk
-- loader can add them after the data is in (unqualified names, see above).
ALTER TABLE orders
    ADD CONSTRAINT orders_customer_id_fkey
    FOREIGN KEY (customer_id) REFERENCES customers (id);
CREATE INDEX orders_customer_id_idx ON orders (customer_id);
