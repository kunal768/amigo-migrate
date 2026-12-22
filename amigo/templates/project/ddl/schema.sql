-- The target's tables, created in the shadow schema for every run.
-- Write them unqualified: Amigo sets the schema.
CREATE TABLE accounts (
    id         bigint PRIMARY KEY,
    email      text,
    created_at timestamptz NOT NULL
);
