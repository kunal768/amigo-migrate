-- Seed generator for the legacy source: ~100,000 customers, ~1,000,000 orders.
--
-- Deterministic: every "random" choice is a hash of the row id plus a salt
-- (pg_temp.rnd), not random(), so rebuilds produce identical data regardless
-- of row order or parallelism.
--
-- What's in here, on purpose:
--   * gaps in both id sequences (two large holes each, plus ~0.5-1% scattered)
--   * NULL and empty-string emails and phones
--   * one-word and three-word names, unicode names, 300-character strings
--   * amounts in odd text formats: '12.5', ' 7.00 ', '1000', '.5'
--   * timestamps inside the 2024/2025 America/New_York DST transitions,
--     including non-existent (spring) and ambiguous (fall) local times
--   * ~0.1% orphan orders whose customer_id matches no customer
--   * a hand-written block of hard cases at the start, middle and end of each
--     id range, so sampled chunks are guaranteed to hit them

\set ON_ERROR_STOP on

-- ---------------------------------------------------------------- helpers

-- Uniform float in [0, 1) derived from (k, salt).
CREATE FUNCTION pg_temp.rnd(k bigint, salt int) RETURNS float8
LANGUAGE sql IMMUTABLE AS $$
    SELECT (hashint8(k * 64 + salt)::bigint & 2147483647)::float8 / 2147483648.0
$$;

-- Deterministic pick from an array.
CREATE FUNCTION pg_temp.pick(arr text[], k bigint, salt int) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT arr[1 + floor(pg_temp.rnd(k, salt) * array_length(arr, 1))::int]
$$;

-- Timestamp: usually uniform over 2019-2025; ~1% land in a 2-hour window
-- around one of four DST transitions (local time, America/New_York).
CREATE FUNCTION pg_temp.local_ts(k bigint, salt int) RETURNS timestamp
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN pg_temp.rnd(k, salt) < 0.01 THEN
            (ARRAY['2024-03-10 01:00', '2024-11-03 00:30',
                   '2025-03-09 01:00', '2025-11-02 00:30']::timestamp[])
                [1 + floor(pg_temp.rnd(k, salt + 1) * 4)::int]
            + make_interval(secs => floor(pg_temp.rnd(k, salt + 2) * 7200))
        ELSE
            timestamp '2019-01-01'
            + make_interval(secs => floor(pg_temp.rnd(k, salt + 3) * 220000000))
    END
$$;

-- ---------------------------------------------------------------- size
-- amigo.seed_scale (a Postgres setting, default 1) shrinks everything for CI.
-- Every size, gap and hard-case position is round(full-size value * scale), so
-- scale 1 produces exactly the full demo data (same fingerprints).

SELECT coalesce(nullif(current_setting('amigo.seed_scale', true), ''), '1')::numeric AS scale \gset
-- Recorded on the database, so tests read the scale the data was built with
-- (tests/scale.py) rather than trusting their own environment.
SELECT format('COMMENT ON DATABASE %I IS %L', current_database(), 'amigo seed scale=' || :'scale') \gexec
SELECT round(103000 * :scale)::bigint  AS n_cust,
       round(20001 * :scale)::bigint   AS ch_a_lo, round(21500 * :scale)::bigint  AS ch_a_hi,
       round(60001 * :scale)::bigint   AS ch_b_lo, round(62000 * :scale)::bigint  AS ch_b_hi,
       round(50000 * :scale)::bigint   AS c_mid,   round(103000 * :scale)::bigint - 12 AS c_end,
       round(1045000 * :scale)::bigint AS n_ord,
       round(100001 * :scale)::bigint  AS oh_a_lo, round(130000 * :scale)::bigint AS oh_a_hi,
       round(500001 * :scale)::bigint  AS oh_b_lo, round(505000 * :scale)::bigint AS oh_b_hi,
       round(520000 * :scale)::bigint  AS o_mid,   round(1045000 * :scale)::bigint - 12 AS o_end,
       round(200000 * :scale)::bigint  AS above_max \gset

-- ---------------------------------------------------------------- customers
-- ids 1..103,000 minus holes 20,001-21,500 and 60,001-62,000, minus ~0.5%.

INSERT INTO legacy.customers (id, full_name, email, phone, created_at)
SELECT
    id,
    CASE
        WHEN r_name < 0.03  THEN fn                                   -- one word
        WHEN r_name < 0.08  THEN fn || ' ' || mn || ' ' || ln         -- three words
        WHEN r_name < 0.081 THEN fn || ' ' || rpad(ln, 299 - length(fn), 'x')  -- 300 chars
        ELSE fn || ' ' || ln
    END,
    CASE
        WHEN r_email < 0.05  THEN NULL
        WHEN r_email < 0.06  THEN ''
        WHEN r_email < 0.065 THEN upper(fn) || '.' || id || '@Example.COM'
        ELSE lower(fn) || '.' || lower(ln) || '.' || id || '@example.com'
    END,
    CASE
        WHEN r_phone < 0.10 THEN NULL
        WHEN r_phone < 0.11 THEN ''
        ELSE '+1-555-' || lpad((id % 10000)::text, 4, '0')
    END,
    pg_temp.local_ts(id, 10)
FROM (
    SELECT
        g AS id,
        -- ~15% of rows draw first and last name from the non-ASCII pools.
        CASE WHEN pg_temp.rnd(g, 7) < 0.15
            THEN pg_temp.pick(ARRAY['José','Zoë','Søren','Björk','Łukasz',
                'François','Nguyễn','李','Øyvind','Siobhán','Анна','محمد',
                'Chloé','Jürgen','Renée'], g, 1)
            ELSE pg_temp.pick(ARRAY['James','Mary','John','Patricia','Robert',
                'Jennifer','Michael','Linda','David','Elizabeth','Ana','Mei',
                'Oluwaseun','Priya','Omar','Grace'], g, 1)
        END AS fn,
        pg_temp.pick(ARRAY['Ann','Lee','Marie','Van','de','Jean','Kumar',
            'O.','Thi','Ray'], g, 2) AS mn,
        CASE WHEN pg_temp.rnd(g, 7) < 0.15
            THEN pg_temp.pick(ARRAY['García','Müller','Øster','Żółć','Nguyễn',
                '王','Иванов','Guðmundsdóttir','Dubois','Rossi'], g, 3)
            ELSE pg_temp.pick(ARRAY['Smith','Johnson','Williams','Brown',
                'Jones','O''Brien','Kowalski','Smith-Jones','Tanaka',
                'Okafor'], g, 3)
        END AS ln,
        pg_temp.rnd(g, 4) AS r_name,
        pg_temp.rnd(g, 5) AS r_email,
        pg_temp.rnd(g, 6) AS r_phone
    FROM generate_series(1, :n_cust) AS g
    WHERE g NOT BETWEEN :ch_a_lo AND :ch_a_hi
      AND g NOT BETWEEN :ch_b_lo AND :ch_b_hi
      AND pg_temp.rnd(g, 0) >= 0.005
) AS s;

-- Hard-case customers at the start (1..12), middle (50,001..50,012) and end
-- (102,989..103,000) of the id range. Upsert so they replace generated rows.
INSERT INTO legacy.customers (id, full_name, email, phone, created_at)
SELECT b.base + e.k, e.full_name, e.email, e.phone, e.created_at::timestamp
FROM (VALUES (0), (:c_mid), (:c_end)) AS b(base)
CROSS JOIN (VALUES
    (1,  'Madonna',               NULL,                      NULL,                '2025-03-09 02:30:00'),  -- 1 word; non-existent local time
    (2,  'José María García',     'jose.garcia@example.com', '',                  '2025-11-02 01:30:00'),  -- 3 words; ambiguous local time
    (3,  'Zoë Øster',             '',                        NULL,                '2025-03-09 01:59:59'),
    (4,  '李小龙',                 NULL,                      '+86 10 1234 5678',  '2025-03-09 03:00:00'),  -- 1 word, CJK
    (5,  'Nguyễn Văn An',         'an.nguyen@example.com',   NULL,                '2025-11-02 00:59:59'),  -- 3 words
    (6,  'Hubert ' || repeat('b', 293),                                                                    -- 300-char name
                                  repeat('e', 288) || '@example.com',                                      -- 300-char email
                                                             repeat('9', 300),                             -- 300-char phone
                                                                                  '2025-11-02 01:00:00'),
    (7,  'Mary O''Brien',         'Mary.OBrien@Example.COM', '555-0100',          '2025-11-02 02:00:00'),
    (8,  'Łukasz Żółć',           'lukasz@example.com',      ' ',                 '2024-03-10 02:15:00'),  -- whitespace phone
    (9,  'Jean Luc Picard',       NULL,                      '',                  '2024-11-03 01:15:00'),
    (10, 'Søren Kierkegaard',     'soren@example.com',       '+45 1234',          '2019-01-01 00:00:00'),
    (11, 'Cher',                  '',                        '',                  '2024-11-03 01:59:59'),
    (12, 'Björk Guðmundsdóttir',  'bjork@example.is',        NULL,                '2024-03-10 03:00:00')
) AS e(k, full_name, email, phone, created_at)
ON CONFLICT (id) DO UPDATE SET
    full_name  = EXCLUDED.full_name,
    email      = EXCLUDED.email,
    phone      = EXCLUDED.phone,
    created_at = EXCLUDED.created_at;

-- ---------------------------------------------------------------- orders
-- ids 1..1,045,000 minus holes 100,001-130,000 and 500,001-505,000, minus ~1%.
-- customer_id is drawn uniformly from existing customers, except ~0.1% of
-- orders, which get an id inside a customer hole or above the max id.

CREATE TEMP TABLE cust_ids AS
SELECT id, row_number() OVER (ORDER BY id) AS rn FROM legacy.customers;
CREATE UNIQUE INDEX ON cust_ids (rn);
SELECT count(*) AS n_cust FROM cust_ids \gset

INSERT INTO legacy.orders (id, customer_id, amount, status, placed_at)
SELECT
    o.id,
    CASE
        WHEN o.r_orphan >= 0.001 THEN c.id
        WHEN o.r_kind < 0.34 THEN :ch_a_lo + floor(o.r_hole * (:ch_a_hi - :ch_a_lo + 1))::bigint  -- customer hole A
        WHEN o.r_kind < 0.67 THEN :ch_b_lo + floor(o.r_hole * (:ch_b_hi - :ch_b_lo + 1))::bigint  -- customer hole B
        ELSE :above_max + o.id                                                                 -- above max customer id
    END,
    CASE
        WHEN o.r_fmt < 0.02  THEN trim_scale(o.cents / 100.0)::text                  -- '12.5', '12'
        WHEN o.r_fmt < 0.03  THEN ' ' || to_char(o.cents / 100.0, 'FM999990.00') || ' '  -- ' 7.00 '
        WHEN o.r_fmt < 0.035 THEN (o.cents / 100)::text                              -- whole dollars, no point
        ELSE to_char(o.cents / 100.0, 'FM999990.00')                                 -- '12.50'
    END,
    1 + floor(o.r_status * 4)::int,
    pg_temp.local_ts(o.id, 20)
FROM (
    SELECT
        g AS id,
        pg_temp.rnd(g, 1) AS r_orphan,
        pg_temp.rnd(g, 2) AS r_kind,
        pg_temp.rnd(g, 3) AS r_hole,
        1 + floor(pg_temp.rnd(g, 4) * :n_cust)::bigint AS cust_rn,
        1 + floor(pg_temp.rnd(g, 5) * 50000)::bigint AS cents,      -- $0.01 .. $500.00
        pg_temp.rnd(g, 6) AS r_fmt,
        pg_temp.rnd(g, 7) AS r_status
    FROM generate_series(1, :n_ord) AS g
    WHERE g NOT BETWEEN :oh_a_lo AND :oh_a_hi
      AND g NOT BETWEEN :oh_b_lo AND :oh_b_hi
      AND pg_temp.rnd(g, 0) >= 0.01
) AS o
JOIN cust_ids AS c ON c.rn = o.cust_rn;

-- Hard-case orders at the start (1..12), middle (520,001..520,012) and end
-- (1,044,989..1,045,000). Each points at the hard-case customer with the same
-- k in the matching customer block, except k=8 and k=9, which are orphans.
INSERT INTO legacy.orders (id, customer_id, amount, status, placed_at)
SELECT
    b.order_base + e.k,
    CASE e.k
        WHEN 8 THEN :ch_a_lo + b.i   -- orphan: inside customer hole A
        WHEN 9 THEN 999999999        -- orphan: far above max customer id
        ELSE b.cust_base + e.k
    END,
    e.amount, e.status, e.placed_at::timestamp
FROM (VALUES (1, 0, 0), (2, :o_mid, :c_mid), (3, :o_end, :c_end))
    AS b(i, order_base, cust_base)
CROSS JOIN (VALUES
    (1,  '12.5',      1, '2025-03-09 02:30:00'),
    (2,  ' 7.00 ',    2, '2025-11-02 01:30:00'),
    (3,  '0.10',      3, '2025-03-09 01:59:59'),
    (4,  '1000',      4, '2025-03-09 03:00:00'),
    (5,  '0',         1, '2025-11-02 00:59:59'),
    (6,  '99999.99',  2, '2025-11-02 01:00:00'),
    (7,  '.5',        3, '2025-11-02 02:00:00'),
    (8,  '12.50',     3, '2024-03-10 02:15:00'),
    (9,  ' 3.3 ',     4, '2024-11-03 01:15:00'),
    (10, '0.01',      1, '2024-11-03 01:00:00'),
    (11, '7.00',      2, '2019-01-01 00:00:00'),
    (12, '  42  ',    3, '2024-03-10 03:00:00')
) AS e(k, amount, status, placed_at)
ON CONFLICT (id) DO UPDATE SET
    customer_id = EXCLUDED.customer_id,
    amount      = EXCLUDED.amount,
    status      = EXCLUDED.status,
    placed_at   = EXCLUDED.placed_at;

ANALYZE legacy.customers;
ANALYZE legacy.orders;
