INSERT INTO pagila_mongo_app_next.customers (customer_id, store_id, first_name, last_name, email, active, created_at,
                                             address_line1, postal_code, city, country)
SELECT _id, (doc ->> 'store_id')::integer, initcap(doc ->> 'first_name'), initcap(doc ->> 'last_name'),
       doc ->> 'email', (doc ->> 'active')::boolean, (doc ->> 'created_at')::timestamptz,
       doc #>> '{address,line1}', doc #>> '{address,postal_code}', doc #>> '{address,city}',
       doc #>> '{address,country}'
FROM amigo_landing.customers
WHERE _id >= :lo AND _id < :hi;
