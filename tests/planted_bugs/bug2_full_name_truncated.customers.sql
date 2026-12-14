-- PLANTED BUG 2: truncates full_name to 50 characters before splitting it.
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
FROM (SELECT id, left(full_name, 50) AS full_name, email, phone, created_at  -- BUG 2
      FROM amigo_landing.customers) AS c
WHERE c.id >= :lo AND c.id < :hi;
