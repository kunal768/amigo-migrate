-- Legacy source schema. Deliberately loose: no foreign keys, amounts as
-- text, status as a bare int, timestamps as local time with no zone
-- (America/New_York).
CREATE SCHEMA legacy;

CREATE TABLE legacy.customers (
    id          bigint PRIMARY KEY,
    full_name   text,
    email       text,
    phone       text,
    created_at  timestamp            -- local time, America/New_York
);

CREATE TABLE legacy.orders (
    id           bigint PRIMARY KEY,
    customer_id  bigint,             -- no FK: ~0.1% point at no customer
    amount       text,               -- e.g. '12.50', '12.5', ' 7.00 '
    status       int,                -- 1..4
    placed_at    timestamp           -- local time, America/New_York
);

GRANT USAGE ON SCHEMA legacy TO amigo_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA legacy TO amigo_reader;
