# Real-data test, December 2026

<!-- Report sections are filled in at the end; the running log below is kept as the test goes. -->

## Running log

Times are UTC. Machine: Apple M1, 16 GB RAM, Docker Desktop 29.2.1 (4 GB, 8 CPUs), macOS 26.

### Install (2026-12-22 07:28)

The venv `~/amigo-rc4` (Python 3.12.7) already existed with 0.2.0rc4 in it. The install was run
again into it, as a user would:

    pip install --no-deps --force-reinstall --index-url https://test.pypi.org/simple/ amigo-migrate==0.2.0rc4   # 1.0 s
    python -c "import importlib.metadata as m; print(m.requires('amigo-migrate'))"                              # to find the dependencies
    pip install --index-url https://pypi.org/simple/ --force-reinstall fastapi 'httpx>=0.29.0' \
        'psycopg-pool>=3.2' 'psycopg[binary]>=3.2' 'pydantic>=2' python-dotenv 'tomlkit>=0.15.3' \
        'uvicorn[standard]' 'pymongo>=4.6'                                                                     # 5.7 s
    pip check          # No broken requirements found.
    amigo --version    # amigo 0.2.0rc4

- Rough edge: installing a TestPyPI release candidate needs the dependency list copied by hand from the
  package metadata, because `--extra-index-url https://test.pypi.org/simple/` would pull TestPyPI's
  fake `fastapi`. Nothing in the docs says how to install a release candidate. (This goes away once the
  release is on PyPI.)

### Databases (07:29)

`docker compose up -d --wait`: 4.4 s. The three Postgres containers were already running from an
earlier demo (6 days up, demo seed at full size); compose recreated staging and target because the
compose file had changed since, and kept the volumes. Because the volumes were older than the
`seed/target/02_shop.sql` mount, the target has no `shop` schema; init scripts only run on an empty
volume. Not a bug, but worth knowing: the MongoDB demo's live schema only exists on fresh volumes.

The demo already owns `app` in the database `amigo` on staging and target. To keep the two apart,
Pagila's staging and target are a new database `pagila` on the same two containers
(`seed/pagila/create_target_db.sh`, locked down the same way as `seed/roles.sh`: PUBLIC revoked,
reader CONNECT only, writer CONNECT/CREATE/TEMP, default SELECT grants to the reader). The source
stays in `amigo`, schema `pagila`.

### Dataset (07:28-07:36)

- Pagila, https://github.com/devrimgunduz/pagila. License: PostgreSQL License (permissive, like
  BSD/MIT). The v3.1.0 tag's `LICENSE.txt` holds MIT text while its README names the PostgreSQL
  License; the maintainer replaced the file with the PostgreSQL License text in October 2026 (commit
  deb2a88, "which the README already names as pagila's licence").
- Pagila `master` (4.1.2) does **not** load on PostgreSQL 17: it uses `uuidv7()` and `VIRTUAL`
  generated columns (PostgreSQL 18) and the `vector` extension. Used tag `pagila-v3.1.0` instead,
  the last release before 4.0.
- The dump is all `public.`-qualified; `seed/pagila/load_source.sh` rewrites it to `pagila.` and
  loads it in 1.9 s, then grants `amigo_reader` USAGE and SELECT.
- Pagila is clean: 0 orphan payments, 0 NULL emails, 0 returns before rental. With clean data every
  quarantine rule would pass without being tested, so `seed/pagila/dirty.sql` plants 17 problems:
  3 NULL emails, 4 customers without an address (FK dropped, `address_id` NULL), 6 orphan payments
  (customers 9001-9003), 4 rentals returned 2 days before they were rented.

Row counts in the source after `dirty.sql`:

| Table | Rows |
| --- | ---: |
| actor | 200 |
| address | 603 |
| category | 16 |
| city | 600 |
| country | 109 |
| customer | 599 |
| film | 1,000 |
| film_actor | 5,462 |
| film_category | 1,000 |
| inventory | 4,581 |
| language | 6 |
| payment (partitioned by month, 7 partitions) | 16,055 |
| rental | 16,044 |
| staff | 2 |
| store | 2 |

### Target design and checker config (07:36-07:50)

- Rough edge: one source table per target table means `customers` can't join `address`, `city` and
  `country` from the source. The design loads `countries`, `cities` and `addresses` first (all
  `sample = "full"`) and `customers` looks them up in `app_next`. Six target tables instead of three.
  The docs say "one source table per target table" under Roadmap > Current limits, but
  docs/config.md doesn't say how to denormalize; the demo's orphan lookup is the only example.
- The checker treats NULL and `''` as equal for `text` (normalize.py). docs/config.md doesn't say
  this for Postgres sources (docs/mongodb.md does for MongoDB). The "no NULL email turned into ''"
  rule therefore has to be an invariant, not a column check.
- Checker `source` expressions can be scalar subqueries over other source tables
  (`(SELECT ci.city FROM pagila.address a JOIN pagila.city ci ...)`). This works, but isn't
  documented.
- Every source query in `configs/pagila.toml` was run by hand as `amigo_reader` before the first run,
  and `amigo.checker.config.load_config` accepts the file.

### MongoDB collection (07:52)

- `docker compose --profile mongo up -d mongo`: 0.5 s (image cached). MongoDB 7.0.26, **no auth**:
  the compose service has no users, so "a MongoDB user with the read role only" (docs/mongodb.md)
  can't be set up without changing the compose file.
- `seed/pagila/to_mongo.py` builds `pagila.customers` from the Postgres source in 1.4 s: 599
  documents, 15,998 embedded payments (the 6 orphan payments have no customer document; customers 13
  and 130 have an empty `payments` array). Messy on purpose: 3 documents without `email`, 4 without
  `address`, 51 payment amounts stored as strings (one per customer padded with spaces).
- BSON dates keep milliseconds, so Pagila's microsecond `payment_date` values lose precision in
  MongoDB. Harmless here (the checker reads MongoDB for this run), but a cross-check against Postgres
  would differ.
- The MongoDB checker can't transform a source value: a `source` is a path, not SQL. Names are stored
  in capitals in the documents and `initcap()`ed in the target, so the column compares
  `upper(t.first_name)` with the raw path, and an invariant checks the case. Emails are stored
  lowercased in the documents for the same reason. Invariants can only compare with fixed numbers,
  computed from the collection when it was built.

### amigo init and amigo serve (07:53-07:57)

- `amigo init pagila-test`: 0.2 s. Its "Next" text says to `cp .env.example .env` and edit it, while
  the Setup page now does this; a new user may not know they can skip the hand edit.
- `amigo serve` on port 8000 printed a setup code, then failed: `[Errno 48] address already in use`
  (another `amigo serve` from an earlier rc4 check was on 8000). The code printed for a server that
  never started. `amigo serve --port 8010` worked.
- Ollama 0.40.22: `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`; `ollama ps` confirms context 16384,
  5.5 GB, 100% GPU. qwen2.5-coder:7b was already pulled (4.7 GB).

### Setup page (07:57-08:05)

- Setup code: a wrong code gives "that isn't the setup code amigo serve printed (restarting it prints
  a new one)". The right code typed in lowercase with spaces (`n34a bf87 9t4g`) is accepted.
- Negative tests from the Database cards, all correct and clearly worded: `postgres` as the source
  ("is a superuser"), `amigo_writer` as Target (read-only) (lists the tables it can write and the
  schemas it can CREATE in), a wrong password (the server's error message). Each test takes about 2 s.
- **The Pagila dump undoes the lockdown.** Its last lines are `REVOKE USAGE ON SCHEMA public FROM
  PUBLIC; GRANT ALL ON SCHEMA public TO PUBLIC;`, so after loading it `amigo_reader` could CREATE in
  `public` on the source. The Source card's test caught this: "Connected, but role amigo_reader is not
  read-only (CREATE on schema public)". Fixed with `REVOKE ALL ON SCHEMA public FROM PUBLIC`, now in
  `load_source.sh`. A good catch by Amigo, of exactly the mistake a real user loading a dump makes.
- **Bug: a failed read-only test still counts as connected.** "Save and test" saved the source even
  though the test refused it, and the step then said "All databases are connected" and "Done". The
  status endpoint (`/api/setup`) counts a slot as done when it is configured, not when it passed its
  test, and runs read the source through a connection with only the session `read_only` flag set
  (`checker/run.py: connect_readonly`); only verify mode re-checks grants. To confirm by experiment
  (see below).
- The page reopens on the first unfinished step. Pressing the first "Test" button after a reload
  therefore tested the model, not a database.
- Model test: "qwen2.5-coder:7b answered in 0.2 s. It will write transforms as fenced SQL, since
  tool calls are off for this endpoint." (the first, cold test loaded the model, about 3 s).
- Tables step: reads `configs/pagila.toml` (the config named in `amigo.toml`), shows sensitive
  columns with a lock. It doesn't show invariants or quarantine rules, and has no way to switch to
  another config file.
- **Bug: New run's preview reads 0 rows for a partitioned source table.** `pagila.payment` is
  partitioned by month; the preview says "payments 0 rows, – chunks" and "about 17,955 rows in 21
  chunks" (16,055 payments missing).

### New run and the dry run (07:42-)

- New run: config, task and endpoint are drop-downs; every config file in `configs/` is listed,
  including `pagila_mongo`. The submit button is named "Start run" or "Start dry run" depending on the
  Dry run box (my first script looked for "Start run" and missed it; a person wouldn't). Maximum
  attempts defaults to 3.
- Admin > Users: a new user form with roles as checkboxes, clear. On the user list, each role is a
  checkbox that saves the moment it's clicked, with no confirmation; one stray click takes a role
  away (audited, but easy to do).
- Dry run 1 (`mig-c4a59ecb9205`, masked, local-ollama) started 07:43:06. The first prompt is 7,461
  tokens; qwen2.5-coder:7b on the M1 generates about 10 tokens/s. For several minutes the run page
  showed "Planning", "0 tokens", "0 ms" and "No model calls yet", with nothing to say a call was in
  progress. Ollama's request log only writes a line when a response finishes, so from the outside the
  run looked stuck; only Ollama's llama-server timing lines showed it was generating.
- Dry run 1 result: **FAILED, attempts_exhausted** after 3 attempts, 6 min 33 s (07:43:06-07:49:39).
  - Attempt 1: 7,461 tokens in / 915 out, 176 s. Countries, cities, addresses and customers (the
    three-way address lookup with outer joins) passed every sample check. Payments failed with an SQL
    error: `column op.customer_id does not exist` (its orphan CTE selected only `payment_id`). The
    transform also selected `pd.paid_at` (not a column of its CTE), never wrote orphans to
    `rejected_rows`, and ended with `ON CONFLICT (payment_id) DO NOTHING`. Rentals were never run: the
    sample stops at the first failing chunk.
  - Attempts 2 and 3: 8,520 and 9,600 tokens in (8,375 and 9,455 cached), 936 tokens out each,
    about 100 s each. The feedback was exact (error, line 34, Postgres's hint), and the model
    resubmitted the same payments statement both times.
  - Sample loads take under 1 s; the model takes 100-180 s per attempt.
- Run page, during and after: the header said "0 tokens · $0 · 0 ms" for the whole run, while the
  Model panel below showed 7,461 / 915 tokens and 2 min 56 s. After the sample had failed, the chunk
  panel still showed "1,166 rows/s, ~1 s left".
- Dry run 2 (`mig-7e7ed59ae7bb`): same config and task, Maximum attempts 5, started 07:50:12.
- Dry run 2 result: **FAILED, budget_context** on attempt 5, 7 min 12 s (07:50:12-07:57:24).
  - Attempt 1 (658 tokens out, 70 s): a different mistake: addresses looked `city_id` up with
    `(SELECT city_id FROM app_next.cities WHERE city = city)` although the task says it is copied.
  - Attempts 2-4: 662 tokens out each, the same addresses statement each time, about 80 s each.
  - Attempt 5: the model wrote 6 statements for `countries` (malformed: "submit exactly one statement
    per table"); the corrective turn's prompt (~11,461 tokens) exceeded the context budget (10,649 =
    16,384 × 0.9 − 4,096 output). Compaction of older attempts didn't make enough room: the fixed
    prefix (system prompt, task, both schemas) alone is 7,461 tokens, 70% of the budget.
  - **Rough edge:** with a 16K local model and a six-table task, about four attempts fit. New run
    accepted "Maximum attempts 5" without saying so.
- qwen2.5-coder:7b, once it has settled on a wrong statement, tends to resubmit it unchanged however
  exact the feedback (dry run 1: payments ×3; dry run 2: addresses ×4).
- What a user does next: make the task description more explicit. Task v2 (now `tasks/pagila.md`;
  v1 kept in the project as `tasks/pagila_v1.md`) keeps every rule and adds: use only real columns,
  copied columns are never looked up, never `ON CONFLICT`, and the statement shapes for the customers
  outer joins and for the quarantine CTE (payments; rentals "the same shape"). The checker config is
  unchanged.
- Dry run 3 (`mig-19984a5457eb`): task v2, 3 attempts, started 07:58:21.
- Dry run 3 result: **FAILED, attempts_exhausted**, 6 min 24 s, 28,995 tokens (07:58:21-08:04:45).
  Task v2 helped with the quarantine CTE (payments and rentals now follow the given shape) but the
  model selected the target names `paid_at` and `rented_at` from the landing tables instead of
  renaming `payment_date` and `rental_date`, and the customers join lost its `a` alias
  (`missing FROM-clause entry for table "a"`). Attempts 2 and 3 resubmitted attempt 1 unchanged
  (864 tokens out each).

### Switching the source to MongoDB (08:05-08:09)

- New run lists `pagila_mongo` with the other configs. With it selected, the preview says "about 0
  rows in 0 chunks", "–" for rows and chunks, and **Start run** stays enabled; nothing says the
  MongoDB source isn't connected.
- **Dry run is off by default** on New run. Choosing another config leaves it off, so the default
  action of the page is a full run.
- Starting the run anyway: HTTP 409 and a toast, "Connect these databases first, on the Setup page:
  Source, MongoDB (read-only)." Clear, but **the Setup page has no MongoDB card**: it shows the
  source card for the config named in `amigo.toml`, and nothing in the UI (Setup, Admin > Settings,
  Admin > Endpoints) changes that. The toast sends the user to a page that can't fix it.
- Workaround: edit `amigo.toml` to `config = "pagila_mongo"`. The server picks this up without a
  restart; Setup then shows "Source, MongoDB (read-only)" **instead of** the Postgres source card (the
  saved `SOURCE_DSN` stays in `.env`, but its card is gone until `amigo.toml` is switched back). One
  install can hold both configs, but only one source kind is visible in Setup at a time.
- The MongoDB card has a "Paste a connection URL instead" switch although the only field it offers
  is the URL. The saved connection is shown as `@localhost:27017/pagila` (a stray `@`, no user).
- **Bug: the MongoDB "read-only" test doesn't test read-only.** The card says "Use a role that can only
  read. Amigo checks this when you test." The compose MongoDB has no auth, so this connection can
  write (an `insertOne` into `pagila` from the same URL succeeded), and the test said only "Connected
  to MongoDB 7.0.26." `connections._test_mongodb` connects and reads the server version, nothing more.
- MongoDB dry run 1 (`mig-ecf8dfe5bf28`): `pagila_mongo`, task `pagila_mongo`, 3 attempts, masked,
  started 08:08:53.
- MongoDB dry run 1 result: **FAILED, attempts_exhausted**, 2 min 23 s, 8,979 tokens. The prompt is
  much smaller (1,971 tokens in on attempt 1), so attempts take 40-55 s. Every attempt failed with an
  SQL error: operator precedence (`doc->>'active'::bool` casts the key `'active'`, not the value) in
  customers, and an invented `doc->'payments'->>elem_path->>'payment_id'` syntax in payments.

### Checking the config without a model (08:12-08:14)

To separate model failures from config mistakes, hand-written transforms (one per table, kept with
the test's scratch files) were run with `amigo load` on staging.

- Sample: verified, 18 chunks, 1.1 s.
- Full load: **rentals failed `content_hash` in 3 chunks** with a correct transform. The failure
  samples showed `"source": null` for rentals whose `return_date` is NULL.
- **Bug in the checker: a quarantine condition that is NULL drops the row from both expected sets.**
  `checker/queries.py: source_digest_sql` counts and hashes the rows to load with
  `FILTER (WHERE NOT (orphan_condition))` and the orphans with `FILTER (WHERE orphan_condition)`. For
  `s.return_date < s.rental_date` and a NULL `return_date` both are NULL, so the 183 unreturned
  rentals are expected neither in the target nor in quarantine. A correct transform that loads them
  fails `content_hash`, and nothing in the message points at NULL logic. (A transform that drops them
  fails `row_count`, because the total counts every source row, so rows aren't lost silently.)
  docs/config.md says "true when the row must be set aside", which reads as "NULL means load it".
  The Go checker has the same filters (`checker-go/sql.go` lines 61, 64 and 97), so the two checkers
  agree and the cross-check can't catch it. Fix: `(condition) IS TRUE` / `IS NOT TRUE` in both, or a
  documented rule. Workaround used: `orphan_condition = "coalesce(s.return_date < s.rental_date, false)"`.
- With the workaround, full load plus `amigo finalize`: **37 of 37 checks pass** (5 foreign keys,
  6 × row_count/content_hash/quarantine, 14 invariants); 6 payments and 4 rentals quarantined with the
  right reasons. So the config is sound and the dry-run failures above are the model's.
- **Planted mistake** (customers with `JOIN` instead of `LEFT JOIN`, which drops customers without an
  address), as a staging sample: caught. `customers.row_count`: "expected 200 rows (loaded +
  quarantined), found 197" in [1, 201) and 199 of 200 in [201, 401); `content_hash` samples name
  customers 10 and 300, both without an address.
- Failure samples are stored raw in `amigo_meta.chunks.failure`, sensitive columns included
  (customer emails), and `amigo_reader` can read them on staging and target. The target holds the same
  values anyway; worth a sentence in docs/security.md.
- CLI rough edges found on the way:
  - `EngineError` reaches the terminal as a Python traceback (`amigo load` while a run holds
    `app_next`; `amigo abandon` on a verified run).
  - A verified full load started with `amigo load` blocks every later load into that database,
    UI dry runs included ("app_next belongs to an unfinished run ... resume, finalize, cut over or
    abandon it first"). Of those four, `abandon` refuses a verified run and `finalize` was already
    done; `reject` exists only for orchestrated runs in the UI. The only way out was
    `amigo cutover --db staging`, which swapped the test load into staging's `app`.
- Admin > Endpoints > Edit: switched `local-ollama` to tool calls with `tool_call_format = "text_json"`
  (docs/models.md suggests it for this model). Saved and audited. `models.toml` kept the old comment
  `# this model answers in fenced SQL blocks` next to the new `supports_tools = true`.
- Dry run 4 (`mig-e054cda3d928`): task v2, text_json tool calls, 3 attempts, started 08:14:15.
- Dry run 4 result: **FAILED, attempts_exhausted**, 4 min 8 s, 84,386 tokens. Attempt 1 read the
  schema, then submitted (after one malformed turn) and failed with an SQL error; attempts 2 and 3
  each hit 3 malformed calls ("no tool call in reply"). For this model text_json tool calls are worse
  than fenced SQL, as `configs/models.toml` in the repo already says. Endpoint reverted to fenced SQL
  from the same UI.

### Experiment: a source that fails the read-only test (08:19)

- Re-granted `ALL ON SCHEMA public TO PUBLIC` on the source (the state Pagila's dump leaves it in).
  Setup, Source card, Test: "Connected, but role amigo_reader is not read-only (CREATE on schema
  public)". The line above the cards still said "All databases are connected." and the step "Done".
- New run, Start dry run: **accepted**; run `mig-91ffd0e9584d` went to PLANNING and read the source.
- The role really could write: `SET default_transaction_read_only = off` then `CREATE TABLE
  public.amigo_reader_can_write (i int)` as `amigo_reader` succeeded (dropped again; grant revoked).
- So **runs don't enforce what the Setup page tests**: the read-only check only runs when a person
  presses Test (and in verify mode), and a failed test doesn't block anything. CLAUDE.md: "Read-only
  access must be enforced by the database, never just by naming or a session setting." Here the only
  thing between a run and a writable source was the session setting.
