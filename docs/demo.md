# The demo scenario

`make demo` migrates a small, deliberately messy legacy application database
into a new schema. Everything in it is synthetic. This page describes the
data, the rules the migration must follow, the mistakes the checker is tested
against, and what the demo run does.

## Source: the `legacy` schema

The source database has two loosely designed tables, with no foreign keys,
amounts stored as text, status as a bare integer, and timestamps stored as
New York wall-clock time with no zone.

```sql
CREATE TABLE legacy.customers (
    id          bigint PRIMARY KEY,
    full_name   text,
    email       text,
    phone       text,
    created_at  timestamp            -- local time, America/New_York
);

CREATE TABLE legacy.orders (
    id           bigint PRIMARY KEY,
    customer_id  bigint,             -- no FK: about 0.1% point at no customer
    amount       text,               -- e.g. '12.50', '12.5', ' 7.00 '
    status       int,                -- 1..4
    placed_at    timestamp           -- local time, America/New_York
);
```

## Target: the `app` schema

The target splits names, stores amounts in cents and timestamps as instants,
uses an enum for status, and has a foreign key from orders to customers.

```sql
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
    customer_id   bigint       NOT NULL,  -- foreign key to customers, added after the load
    amount_cents  bigint       NOT NULL CHECK (amount_cents >= 0),
    status        order_status NOT NULL,
    placed_at     timestamptz  NOT NULL
);
```

The full set of rules the migration must follow, which is also what the agent
is given, is in [tasks/demo.md](../tasks/demo.md). Orders whose customer
doesn't exist must be set aside in a quarantine table with a reason, not
loaded and not dropped.

## The seed

`seed/source/02_seed.sql` generates the source deterministically, so every
rebuild produces the same data (`scripts/check_seed.sh` prints its
fingerprints). At full size it has about 1.1 million rows:

- about 99,000 customers and 1,000,000 orders;
- about 0.1% orphan orders (988) whose `customer_id` matches no customer;
- gaps in both id sequences: two large holes in each, plus scattered missing
  ids, so chunk boundaries don't line up with round numbers;
- names in many scripts and with accents (about 15% contain non-ASCII
  characters), one-word and three-word names, and 300-character names and
  emails;
- NULL and empty-string emails and phones, and values that are only
  whitespace;
- amounts in odd text formats: `'12.5'`, `' 7.00 '`, `'1000'`, `'.5'`;
- about 1% of timestamps inside the daylight-saving changes of 2024 and 2025
  in America/New_York, including local times that don't exist (spring
  forward) and times that happen twice (fall back);
- a hand-written block of hard cases at the start, middle and end of each id
  range, so the chunks a sample run picks always contain them.

`AMIGO_SEED_SCALE` builds a smaller copy with the same features (CI uses 0.1).

## The seven planted bugs

`tests/planted_bugs/` holds seven plausible transform mistakes. The tests run
each one through the engine and require the checker to report the listed
checks as failed, and require the correct transforms to pass.

| Bug | Mistake | Checks that fail |
| --- | --- | --- |
| 1 | Drops customers with a NULL email | customers row count and content hash; the NULL-or-empty email count invariant |
| 2 | Truncates `full_name` to 50 characters before splitting | customers content hash |
| 3 | Treats New York local times as UTC | customers content hash |
| 4 | Rounds amounts to whole dollars | orders content hash; the amount total invariant |
| 5 | Loads orphan orders | orders quarantine and content hash; the customer-exists invariant |
| 6 | Drops orphan orders without recording them | orders quarantine and row count |
| 7 | Chunk boundary off by one (`id > :lo`) | orders row count and content hash, in every chunk |

## What the demo run does

The demo uses a stub model (`scripts/stub_model.py`) instead of a real one.
On its first attempt it submits bug 1, so the sample check fails and the run
shows the failing checks and sample rows. On the second attempt it submits
the correct transforms, which pass the sample check, the full load and the
final check. The run then waits for approval: log in as `demo-approver` to
approve the cutover.

From a clean checkout on a laptop with a fast connection, `make demo` reached
the approval step in 49 seconds, including the Postgres image pull and the
npm and Python installs.

## A known limit: where names are split

The checker verifies that `first_name` and `last_name`, joined with a space,
equal the source `full_name`, so nothing is lost or truncated. It doesn't
check where the split happens: "José María / García" and "José / María
García" both pass. The only check on the split itself is that a non-empty
`full_name` never produces an empty `first_name`.
