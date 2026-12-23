INSERT INTO pagila_app_next.addresses (address_id, line1, line2, district, postal_code, phone, city_id)
SELECT address_id, address, NULLIF(address2, ''), district, NULLIF(postal_code, ''), NULLIF(phone, ''), city_id
FROM amigo_landing.address
WHERE address_id >= :lo AND address_id < :hi;
