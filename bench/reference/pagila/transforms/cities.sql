INSERT INTO pagila_app_next.cities (city_id, name, country_id)
SELECT city_id, city, country_id FROM amigo_landing.city
WHERE city_id >= :lo AND city_id < :hi;
