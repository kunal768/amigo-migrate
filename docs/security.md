# Security model

To report a vulnerability, see [SECURITY.md](../SECURITY.md).

- **Read access is enforced by Postgres.** Every read connection uses the
  `amigo_reader` role, which has SELECT-only grants. Only the engine and the
  cutover module hold the target's write connection, and tests fail if any
  other module uses it. Amigo checks that each read-only login really can't
  write (no table privileges beyond SELECT, no CREATE on any schema, not a
  superuser) when you press Test on the Setup page and again at the start of
  every run and verification, and refuses one that can. A login fails this when
  every role may create in `public`, the default before PostgreSQL 15 and in
  some dumps; `REVOKE CREATE ON SCHEMA public FROM PUBLIC;` fixes it.
- **The checker never uses a model,** and always reads the real source, never
  the landing tables the agent's SQL reads from.
- **The agent can't see the answer key.** It never reads `configs/` or the
  checker's column mapping, and does no file I/O. It gets the two schemas, the
  task description and masked feedback. Tests fail if a mapping expression
  appears in any prompt.
- **Data exposure is set per run:** `schema_only`, `masked` (default) or
  `raw`. Columns an admin tags as sensitive (email and phone in the demo
  config) are never sent to a model as values under any policy; the model
  gets a description such as `[31 chars: letters, digits, punctuation]`.
  Under `masked`, other text and timestamps are replaced with
  shape-preserving fakes, and numbers are sent as they are. Tables with
  tagged columns can only use endpoints marked `internal`.
  The one exception is MigrationBench, on its own datasets only (public
  sample data and Amigo's synthetic demo): `amigo bench` drops a contract's
  tags in memory for an endpoint not marked `internal`, and the result file
  says so (`tags_stripped`). No other run can ask for it, and a bench run on
  an `internal` endpoint keeps them ([bench/README.md](https://github.com/kunal768/amigo-migrate/blob/main/bench/README.md)).
- **API responses never contain raw values of tagged columns,** for any role,
  with one exception that is off by default: **revealing a sample row.** An
  admin can allow chosen roles to reveal the raw tagged values of one failing
  sample row at a time, from a run's chunk failures, its final report or a
  verification. Each reveal is a separate request that the server records in
  the audit log (user, role, run or verification, table, columns, check and
  key, never the values); a refused reveal is recorded too. Revealed values go
  only to that person: nothing about the run changes, so they never reach a
  model. Every other response stays as it was, for every role.

      uv run amigo admin settings --reveal-roles approver   # or the switch on the Admin page
      uv run amigo admin settings --reveal-roles none       # nobody (the default)
- **Source profiles hold no text values by default** ([profiling](profile.md)):
  counts, rates and lengths, plus the min and max of numbers and dates, which
  are real values. Nothing is computed from a tagged column: it holds its name
  and type only, in the saved profile and in every API response, for any role.
  An admin can turn on `profile-top-values`, which adds the
  most common values of low-cardinality columns, never for tagged columns or
  columns whose names look personal; the change is audited. Before a profile
  reaches a model, tagged columns are cut to name and type, for every
  endpoint. For an endpoint not marked `internal`, personal-looking columns are
  cut the same way and top values are removed.

      uv run amigo admin settings --profile-top-values on    # off is the default
- **Data from the database is marked untrusted** in prompts, and the model is
  told not to follow instructions inside it.
- **Roles and separation of duties.** Amigo has four roles: `viewer` (read
  runs, reports and the audit log), `operator` (start runs and dry runs,
  resume), `approver` (approve the cutover, reject, roll back) and `admin`
  (users, tokens, endpoints, column tags, settings). Roles don't include each
  other: an admin can't approve and an approver can't start runs unless they
  also hold those roles. By default the person who started a run can't
  approve it. **A one-person install gives its user all four roles and
  turns separation of duties off**, either with the commands below or with
  the switch on the Admin page. Both changes are recorded in the audit log.

      uv run amigo admin create-user --username you --role viewer --role operator --role approver --role admin
      uv run amigo admin settings --separation-of-duties off

- **The first admin.** There is no sign-up. While no user exists, `amigo
  serve` prints a one-time setup code (12 characters, about 59 bits) and the
  UI shows a setup screen that asks for it. Only someone who can read the
  server's output can create the first admin, who gets every role. The code
  is stored only as a hash, works once, is replaced on every restart, and
  stops working as soon as any user exists (including one made with `amigo
  admin create-user`). Tries are throttled and locked out like sign-ins, and
  failures and the creation are in the audit log.

- **Every user action is in the audit log** with the user and role,
  including refused actions.
- **Sign-in.** Passwords are hashed with scrypt and must be at least 12
  characters. Repeated failures lock the account for 15 minutes; lockouts and
  rate limits survive restarts. API tokens are stored hashed.
- **One origin.** The API is served under `/api` from the same origin as the
  UI, with no CORS. Cookie-authenticated requests that change anything need
  the `X-Amigo-Request: 1` header. The server warns at startup if it listens
  on a public address without secure cookies.
- **Runs use a snapshot.** A run keeps the checker config, endpoint and task
  it started with, including when it resumes.
- **Runs use only an approved contract.** Approving a contract records the
  SHA-256 of its config, its parsed checker config, its target DDL and its
  task, with who approved it and when. A run refuses to start, and a resumed
  run stops, if any of them differ. The approver must be a different user
  from the one who requested the draft (when separation of duties is on).
  A drafted sensitive tag counts from the moment the draft exists; only an
  approver can remove one, and the removal is audited.
  See [Reviewing and approving](review.md).
- **A drafted target DDL is approved on its own.** It may hold only
  `CREATE TABLE`, `CREATE TYPE ... AS ENUM`, `CREATE INDEX`, `ALTER TABLE ...
  ADD/VALIDATE CONSTRAINT` and `COMMENT ON` its own objects, with unqualified
  names, no `GRANT`, `REVOKE`, `DROP`, role or function statements, and no
  function calls but a short list of plain built-ins. The check reads the
  files with Postgres's own parser (pglast), refuses transaction control
  (`BEGIN`, `COMMIT`, `ROLLBACK`, `SAVEPOINT` and the like), and the engine
  then runs exactly the parsed statements, one call each over the extended
  protocol, which refuses a string holding a second statement. It is
  built in a scratch schema that is always rolled back (the build stops if a
  statement ever ended its transaction), then approved by an
  approver (separation of duties applies), and a run needs both approvals.
  It runs only in `amigo/engine/ddl.py` with the target's write login, never
  through a connection a model holds. The model sees the contract's table and
  column names, never its mapping expressions. See
  [Drafting the target DDL](target-ddl.md).
- **Quarantined rows are kept until you prune them.** Rows a run set aside
  (`amigo_meta.rejected_rows`) and its chunk ledger stay in the destination
  database as an audit record, also for runs that failed. They can hold
  source data, tagged columns included. `amigo prune --older-than 30d`
  deletes them for runs that failed, were abandoned, rejected, rolled back or
  cut over longer ago than that; `--dry-run` shows what it would delete and
  `--db staging` prunes the staging database. A run that is loading, loaded
  or waiting for approval is never touched, the run's own row and report are
  kept, and each prune is recorded in the audit log with the runs and row
  counts it deleted. A pruned run's page no longer shows its chunk grid.

Screenshots use synthetic demo data.

![A run's approval panel telling an approver that someone else must approve](images/approval-separation-of-duties.png)
*The approver who started this run is asked to find another approver.*

![Admin screen for column tags](images/admin-column-tags.png)
*An admin tags the columns that must never reach a model.*
