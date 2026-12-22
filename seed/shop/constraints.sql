-- Cross-table constraints for the MongoDB demo, added during FINAL_CHECK (NOT VALID, then VALIDATE).
ALTER TABLE order_items
    ADD CONSTRAINT order_items_order_id_fkey
    FOREIGN KEY (order_id) REFERENCES orders (id) NOT VALID;
ALTER TABLE order_items VALIDATE CONSTRAINT order_items_order_id_fkey;
