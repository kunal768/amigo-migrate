-- Secondary indexes. Unqualified names: run with search_path set to the
-- schema (app, app_next, ...). The engine creates these AFTER the bulk load,
-- during FINAL_CHECK, because building an index once is far cheaper than
-- maintaining it through a million single-chunk inserts.
CREATE INDEX orders_customer_id_idx ON orders (customer_id);
