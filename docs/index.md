---
title: Amigo
hide:
  - navigation
  - toc
---

<div class="amigo-hero" markdown>

# Verified data migrations, drafted by AI and approved by people

A model drafts the migration. A person approves it. A checker that never uses a model compares every
chunk of the new data with the source, and nothing goes live until the checks pass and a second
person approves the cutover.

[Get started](getting-started.md){ .md-button .md-button--primary }
[See the demo](demo.md){ .md-button }
[GitHub](https://github.com/kunal768/amigo-migrate){ .md-button }

```
pip install amigo-migrate
```

</div>

![From a one-line goal to a verified cutover: the model drafts the contract, a person edits and approves it, then a dry run, a full run, the cutover and a check](media/c-goal-to-cutover.gif)

<p class="amigo-caption">From a one-line goal to a verified cutover in 28 seconds, with no config file edited. Synthetic demo data.</p>

## Why Amigo

A model can write a migration's mapping and SQL in minutes. Knowing that it's right is the hard part:
one inner join where a left join belonged quietly drops rows, and nobody notices until a report is
wrong in production. Amigo lets the model do the drafting and keeps it away from the proof.

## How it works

<div class="grid cards" markdown>

-   **1. Describe**

    ---

    Write the migration in a line: "move customers and payments into `app`, amounts in integer
    cents, orphaned payments go to quarantine".

-   **2. Draft**

    ---

    A model reads both schemas and a [profile](profile.md) of the source and drafts the contract:
    tables, keys, mappings, quarantine rules and invariants, each with a reason.

-   **3. Review and approve**

    ---

    A person edits the draft, and an approver who didn't ask for it approves it. The contract is
    then hashed and locked. [How review works](review.md)

-   **4. Run**

    ---

    The model writes the transforms without seeing the contract it's graded on. Chunks load into a
    shadow schema, and each one is checked against the real source.

-   **5. Prove**

    ---

    Row counts, row hashes, quarantine and invariants, computed in SQL by a checker with no model in
    it, plus a second checker in Go that checks the first.

-   **6. Cut over**

    ---

    An approver swaps the shadow schema in with one rename. Rollback swaps it back, and every step
    is in the audit log.

</div>

## Tested on real data

| Dataset | Result |
| --- | --- |
| **Pagila** (16,055 payments) | A contract drafted from a one-line goal matched the reference on 6 of 6 tables and keys, 2 of 2 quarantine rules and 4 of 4 sensitive columns, and found 7 of 14 invariants. |
| **Chinook** (7 tables, about 6,900 rows), into an empty target | The model drafted the contract and the target tables for $0.23. The load passed 60 of 60 checks. |
| **MongoDB** (599 documents, 15,998 embedded payments) | All 16 checks pass, and a login that can write is refused. |

The model reads table structures and a profile, never the rows, so the cost of drafting depends on
the number of tables, not the number of rows. The first [model results](evaluation.md) and
MigrationBench, an open benchmark graded by the same checker, are in the
[repository](https://github.com/kunal768/amigo-migrate/blob/main/bench/README.md).

## What it works with

<div class="grid cards" markdown>

-   **Databases**

    ---

    PostgreSQL or [MongoDB](mongodb.md) into PostgreSQL. [Verify mode](verify.md) checks a migration
    that another tool loaded.

-   **Models**

    ---

    Any OpenAI-compatible endpoint, including local models through Ollama.
    [Connecting models](models.md)

-   **Transforms**

    ---

    SQL, or [Python](python-transforms.md) inside a locked-down container.

-   **Sensitive data**

    ---

    Tagged and personal-looking columns reach an external model as name and type only.
    [Security](security.md)

</div>

## Read next

- [Getting started](getting-started.md): install, set up the first admin, connect the databases and
  start a dry run.
- [Drafting a contract](drafting.md) and [reviewing and approving](review.md).
- [Design decisions](design.md): why Amigo works the way it does.
- Reference for the [command line](reference/cli.md), the [HTTP API](reference/api.md) and
  [roles](reference/roles.md), generated from the code.
