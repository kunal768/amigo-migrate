-- Indexes, added after the load.
CREATE INDEX cities_country_id_idx ON cities (country_id);
CREATE INDEX addresses_city_id_idx ON addresses (city_id);
CREATE INDEX customers_country_idx ON customers (country);
CREATE INDEX customers_email_idx ON customers (email);
CREATE INDEX payments_customer_id_idx ON payments (customer_id);
CREATE INDEX payments_paid_at_idx ON payments (paid_at);
CREATE INDEX rentals_customer_id_idx ON rentals (customer_id);
