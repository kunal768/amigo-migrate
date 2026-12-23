INSERT INTO chinook_app_next.customers (customer_id, first_name, last_name, company, email, phone, city, country,
                                        support_rep_id)
SELECT customer_id, first_name, last_name, company, lower(btrim(email)), phone, city, country, support_rep_id
FROM amigo_landing.customer
WHERE customer_id >= :lo AND customer_id < :hi;
