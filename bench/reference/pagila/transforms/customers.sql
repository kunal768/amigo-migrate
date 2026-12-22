INSERT INTO pagila_app_next.customers (customer_id, store_id, first_name, last_name, email, active, created_on,
                                       address_id, address_line1, city, country)
SELECT c.customer_id, c.store_id, initcap(c.first_name), initcap(c.last_name), lower(c.email), c.active = 1,
       c.create_date, c.address_id, a.line1, ci.name, co.name
FROM amigo_landing.customer c
LEFT JOIN pagila_app_next.addresses a ON a.address_id = c.address_id
LEFT JOIN pagila_app_next.cities ci ON ci.city_id = a.city_id
LEFT JOIN pagila_app_next.countries co ON co.country_id = ci.country_id
WHERE c.customer_id >= :lo AND c.customer_id < :hi;
