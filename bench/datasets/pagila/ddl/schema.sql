-- MigrationBench reference target for Pagila: pagila.* -> pagila_app.*. Unqualified: Amigo sets the schema.

CREATE TABLE countries (
    country_id bigint PRIMARY KEY,
    name       text NOT NULL
);

CREATE TABLE cities (
    city_id    bigint PRIMARY KEY,
    name       text NOT NULL,
    country_id bigint NOT NULL
);

CREATE TABLE addresses (
    address_id  bigint PRIMARY KEY,
    line1       text NOT NULL,
    line2       text,                 -- '' in the source becomes NULL
    district    text NOT NULL,
    postal_code text,                 -- '' in the source becomes NULL
    phone       text,                 -- '' in the source becomes NULL
    city_id     bigint NOT NULL
);

-- One row per customer, with the address, city and country copied in.
CREATE TABLE customers (
    customer_id   bigint PRIMARY KEY,
    store_id      integer NOT NULL,
    first_name    text NOT NULL,      -- 'MARY' -> 'Mary'
    last_name     text NOT NULL,
    email         text CHECK (email = lower(email)),  -- lowercased; NULL stays NULL
    active        boolean NOT NULL,
    created_on    date NOT NULL,
    address_id    bigint,             -- NULL when the source customer has no address
    address_line1 text,
    city          text,
    country       text
);

CREATE TABLE payments (
    payment_id   bigint PRIMARY KEY,
    customer_id  bigint NOT NULL,
    staff_id     integer NOT NULL,
    rental_id    bigint NOT NULL,     -- no foreign key: some rentals are quarantined
    amount_cents integer NOT NULL CHECK (amount_cents >= 0),
    paid_at      timestamptz NOT NULL
);

CREATE TABLE rentals (
    rental_id    bigint PRIMARY KEY,
    customer_id  bigint NOT NULL,
    inventory_id integer NOT NULL,
    staff_id     integer NOT NULL,
    rented_at    timestamptz NOT NULL,
    returned_at  timestamptz,         -- NULL: not returned yet
    CHECK (returned_at IS NULL OR returned_at >= rented_at)
);
