-- Foreign keys, added NOT VALID after the load and then validated.
ALTER TABLE cities    ADD CONSTRAINT cities_country_fk    FOREIGN KEY (country_id)  REFERENCES countries (country_id);
ALTER TABLE addresses ADD CONSTRAINT addresses_city_fk    FOREIGN KEY (city_id)     REFERENCES cities (city_id);
ALTER TABLE customers ADD CONSTRAINT customers_address_fk FOREIGN KEY (address_id)  REFERENCES addresses (address_id);
ALTER TABLE payments  ADD CONSTRAINT payments_customer_fk FOREIGN KEY (customer_id) REFERENCES customers (customer_id);
ALTER TABLE rentals   ADD CONSTRAINT rentals_customer_fk  FOREIGN KEY (customer_id) REFERENCES customers (customer_id);
