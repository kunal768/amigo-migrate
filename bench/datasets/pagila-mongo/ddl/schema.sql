-- MigrationBench reference target for pagila-mongo: pagila.customers (MongoDB) -> pagila_mongo_app.*.
CREATE TABLE customers (
    customer_id   bigint PRIMARY KEY,
    store_id      integer NOT NULL,
    first_name    text NOT NULL,      -- 'MARY' -> 'Mary'
    last_name     text NOT NULL,
    email         text,               -- NULL when the document has no email
    active        boolean NOT NULL,
    created_at    timestamptz NOT NULL,
    address_line1 text,               -- NULL when the document has no address
    postal_code   text,
    city          text,
    country       text
);

CREATE TABLE payments (
    payment_id   bigint PRIMARY KEY,
    customer_id  bigint NOT NULL,
    position     integer NOT NULL,    -- the payment's index in the document's payments array, from 0
    staff_id     integer NOT NULL,
    rental_id    bigint NOT NULL,
    amount_cents integer NOT NULL CHECK (amount_cents >= 0),
    paid_at      timestamptz NOT NULL
);
