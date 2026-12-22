-- MigrationBench reference target for Chinook: chinook.* -> chinook_app.*. Unqualified: Amigo sets the schema.

CREATE TABLE genres (
    genre_id bigint PRIMARY KEY,
    name     text
);

CREATE TABLE artists (
    artist_id bigint PRIMARY KEY,
    name      text
);

CREATE TABLE albums (
    album_id  bigint PRIMARY KEY,
    title     text NOT NULL,
    artist_id bigint NOT NULL
);

-- The genre's name is copied in; NULL when the source track has no genre.
CREATE TABLE tracks (
    track_id         bigint PRIMARY KEY,
    name             text NOT NULL,
    album_id         bigint,
    genre            text,
    composer         text,
    duration_ms      integer NOT NULL,
    size_bytes       integer,
    unit_price_cents integer NOT NULL CHECK (unit_price_cents >= 0)
);

CREATE TABLE customers (
    customer_id    bigint PRIMARY KEY,
    first_name     text NOT NULL,
    last_name      text NOT NULL,
    company        text,
    email          text CHECK (email = lower(btrim(email))),  -- trimmed and lowercased; NULL stays NULL
    phone          text,
    city           text,
    country        text,
    support_rep_id bigint
);

CREATE TABLE invoices (
    invoice_id      bigint PRIMARY KEY,
    customer_id     bigint NOT NULL,
    invoiced_at     timestamptz NOT NULL,   -- the source's invoice_date is UTC local time
    billing_country text,
    total_cents     integer NOT NULL CHECK (total_cents >= 0)
);

CREATE TABLE invoice_lines (
    invoice_line_id  bigint PRIMARY KEY,
    invoice_id       bigint NOT NULL,
    track_id         bigint NOT NULL,
    unit_price_cents integer NOT NULL CHECK (unit_price_cents >= 0),
    quantity         integer NOT NULL CHECK (quantity > 0)
);
