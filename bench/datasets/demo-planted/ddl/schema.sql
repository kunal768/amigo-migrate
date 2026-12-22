-- Target ("app") tables. Names are UNQUALIFIED on purpose: run this with
-- search_path set to the schema you are creating (app, app_next, ...).
-- The enum lives in the same schema, so renaming the schema at cutover
-- carries the type with it.
--
-- Legacy status codes map to: 1=pending, 2=paid, 3=shipped, 4=cancelled.

CREATE TYPE order_status AS ENUM ('pending', 'paid', 'shipped', 'cancelled');

CREATE TABLE customers (
    id          bigint      PRIMARY KEY,
    first_name  text        NOT NULL,
    last_name   text,                    -- NULL for one-word names
    email       text,
    phone       text,
    created_at  timestamptz NOT NULL
);

CREATE TABLE orders (
    id            bigint       PRIMARY KEY,
    customer_id   bigint       NOT NULL,
    amount_cents  bigint       NOT NULL CHECK (amount_cents >= 0),
    status        order_status NOT NULL,
    placed_at     timestamptz  NOT NULL
);
