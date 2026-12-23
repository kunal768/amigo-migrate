# Drafting the target DDL

Amigo loads into tables that already exist: every run builds `app_next` from the target's DDL
(`schema.sql`, `indexes.sql`, `constraints.sql`). When the target has no tables yet, for example on a
first migration into a new database, a model can draft that DDL too. A person approves it on its own,
after the contract.

## When it applies

When you draft a contract (`amigo draft`, or **Draft the contract** on the Contracts page) and the
target's live schema has no tables, the contract names `ddl/<name>/` as its target DDL, even though
those files don't exist yet. Review and approve the contract as usual ([Reviewing and
approving](review.md)). The approval records the DDL as pending, and no run can use the contract until
the DDL is approved.

If you write the DDL yourself, put the three files where the config's `[target_ddl]` points and
approve them with `amigo contract approve <name> --ddl`.

## Drafting it

On the **Contracts** page, a contract waiting for its DDL appears under **Target DDL**. An operator
picks a model endpoint, optionally adds a note ("money as bigint cents"), and clicks **Draft the DDL**.
From the command line:

```
amigo draft-ddl migration --note "money as bigint cents"
```

The model sees:

- the approved contract's tables as names, key columns and column names, never its mapping
  expressions or quarantine rules;
- the approved task description and the approver's answers to the contract's open questions;
- the source schema, read from the catalog by `amigo_reader`;
- the source profile, through the same data-exposure policy as the contract drafter: stripped for an
  endpoint not marked `internal` ([Profiling the source](profile.md));
- your note.

The draft lands in `ddl/<name>.draft/`. Before you see it, Amigo checks it twice, and sends the errors
back to the model once if either check fails:

1. **Statically**, on the parse tree Postgres's own parser gives (pglast), so a string can't hide a
   statement from the check. `schema.sql` may only hold `CREATE TABLE`, `CREATE TYPE ... AS ENUM` and `COMMENT
   ON`; `indexes.sql` only `CREATE [UNIQUE] INDEX` and `COMMENT ON`; `constraints.sql` only `ALTER
   TABLE ... ADD CONSTRAINT`, `ALTER TABLE ... VALIDATE CONSTRAINT` and `COMMENT ON`. A comment may
   only be on a table, column, type, index or constraint. Names must be unqualified: the engine runs
   each file with `search_path` set to the shadow schema alone. Refused anywhere in the files: `GRANT`,
   `REVOKE`, `DROP`, role statements, `CREATE FUNCTION` and triggers, `SET`, data statements,
   partitions, inheritance, tablespaces, subqueries, transaction control (`BEGIN`, `COMMIT`,
   `ROLLBACK`, `SAVEPOINT`, ...), object id casts (`'other.seq'::regclass`) and dollar quoting.
   A `DEFAULT`, `CHECK`, generated column or index expression runs with the write login on every
   insert, so it may call only plain built-ins: `now`, `lower`, `upper`, `length`, `char_length`,
   `octet_length`, `btrim`, `ltrim`, `rtrim`, `trim`, `coalesce`, `nullif`, `abs`, `round`,
   `greatest`, `least`, `gen_random_uuid`, `position`, `substring`, `left` and `right`.
2. **In a database.** The engine builds the three files in a scratch schema on staging, with the
   staging write login, inside a transaction that is always rolled back. It runs the parsed statements
   one call each over the extended protocol, never a file's text as one query, and stops if a statement
   ever ended the transaction. Every other build of the DDL (the shadow schema, indexes and
   constraints on staging and the target) runs it the same way. What they create must be
   exactly the contract's tables, each with its key as the primary key and every column the contract
   loads.

Tokens and cost are recorded and capped (`--max-cost`, default $1.00).

## Reviewing and approving it

**Review the DDL** opens the three files beside what the contract needs, with the model's reason for
each table and any questions it raised. Anyone who may edit drafts can change the files and **Save**;
each save runs both checks again and refuses SQL that fails them. **Approve** needs the approver role
and, with separation of duties on, a different person from the one who asked for the draft. You
confirm by typing the contract's name. Amigo then writes `ddl/<name>/` with an "Approved by" header,
records the files' SHA-256 (audited as `ddl_approved`), and deletes the draft.

A run then needs both approvals: the contract's, and the DDL's with a matching hash. The run's
snapshot keeps the DDL's hash, and a resumed run stops if the files changed.

## The run and the first cutover

The DDL runs only through `amigo/engine/ddl.py`, with the target's write login, never through a
connection a model holds. While the target's live schema has no tables, the transform agent's view of
the target is built from the approved DDL in the same rolled-back scratch schema.

The first cutover renames `app_next` to `app`, with no `app_prev` to keep. Rolling it back is refused:
there is no earlier schema to go back to. Run a new migration instead, or drop the schema yourself.
