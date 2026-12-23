INSERT INTO pagila_app_next.countries (country_id, name)
SELECT country_id, country FROM amigo_landing.country
WHERE country_id >= :lo AND country_id < :hi;
