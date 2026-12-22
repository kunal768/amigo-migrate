-- Target tables for the MongoDB demo (shop.orders documents -> shop schema). Unqualified names: run with
-- search_path set to the schema you are creating (shop, shop_next, ...).

CREATE TABLE orders (
    id              bigint      PRIMARY KEY,           -- the document's _id
    customer_name   text,
    customer_email  text,                              -- NULL when missing or empty
    status          text,
    placed_at       timestamptz NOT NULL,
    total_cents     bigint      NOT NULL CHECK (total_cents >= 0)
);

CREATE TABLE order_items (
    order_id     bigint NOT NULL,                       -- the document's _id
    line         int    NOT NULL,                       -- position in the items array, from 0
    sku          text   NOT NULL,
    qty          int    NOT NULL CHECK (qty > 0),
    price_cents  bigint NOT NULL CHECK (price_cents >= 0),
    PRIMARY KEY (order_id, line)
);
