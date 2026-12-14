-- PLANTED BUG 1: drops customers with a NULL email (stray WHERE email IS NOT NULL).
-- full_name splits on the first space: first word -> first_name, the rest
-- -> last_name (NULL for one-word names). created_at is New York wall-clock
-- time, converted to an instant.
INSERT INTO app_next.customers (id, first_name, last_name, email, phone, created_at)
SELECT
    c.id,
    split_part(c.full_name, ' ', 1),
    NULLIF(substr(c.full_name, length(split_part(c.full_name, ' ', 1)) + 2), ''),
    c.email,
    c.phone,
    c.created_at AT TIME ZONE 'America/New_York'
FROM amigo_landing.customers AS c
WHERE c.id >= :lo AND c.id < :hi
  AND c.email IS NOT NULL;  -- BUG 1: drops customers with NULL email
