# Reviewing and approving a contract

A drafted contract ([Drafting a contract](drafting.md)) is not used by any run. A person reviews it on
the **Review** screen, a second person with the approver role approves it, and from then on every run
checks that the contract it uses is byte for byte the one that was approved.

## The Review screen

Open **Contracts** in the top bar, then a draft under **Waiting for review**. The screen shows the draft
as a diff against the approved contract of the same name, or against nothing for a new contract,
grouped by table:

- every item (a table's settings, a column mapping, a quarantine rule, an invariant) with the model's
  one-line reason for it;
- new, changed and dropped items marked, with the approved value struck out next to the new one;
- the open questions the model raised, each with a box for the answer;
- the task description the transform agent will see, which you can edit.

For each item you can **Accept** it, **Edit** it (a form, no TOML) or **Remove** it. **Accept table**
accepts every item of a table at once. **Save** keeps your edits, removals, answers and task text in the
draft, so another person can pick it up. Accepting is per person: an approver accepts each item
themselves, even after an operator has gone through the draft.

The source, the target DDL and the schema names come from the project and can't be changed here. When
the target has no tables yet, the DDL is drafted and approved on its own after the contract: see
[Drafting the target DDL](target-ddl.md).

### Sensitive tags

A column the draft tags as sensitive is treated as tagged from the moment the draft exists. An
operator can add a tag but not remove one: only an approver can, and the removal is audited
(`sensitive_tag_removed`).

## Approving

**Approve** is enabled when:

- you have the approver role;
- you didn't request the draft (separation of duties, when it is on);
- every item is accepted or removed;
- every open question has an answer;
- the task description isn't empty.

You confirm by typing the contract's name. Amigo then writes `configs/<name>.toml` and `tasks/<name>.md`
(with an "Approved by" header and the answers kept in the file), deletes the draft files and records:

| Recorded | What it is |
| --- | --- |
| `config_sha256` | SHA-256 of the config file's bytes |
| `checker_config_sha256` | SHA-256 of the parsed checker config |
| `ddl_sha256` | SHA-256 of the target DDL files the config names, or `pending` when they are still to be drafted ([Drafting the target DDL](target-ddl.md)) |
| `task_sha256` | SHA-256 of the task file's bytes |
| who and when | the approver, the person who requested the draft, and the time |

The audit entry (`contract_approved`) has the hashes, the answers and the list of items the reviewers
removed, added or edited compared with what the model drafted.

A contract written by hand (no draft, such as the `configs/demo.toml` that `amigo init` writes) is
approved from the command line: the Review screen and the API approve only drafts, for now.
`amigo contract approve <name> --user <approver>` approves the files as they are on disk. It asks for
the password (or reads it from `--password-env`), checks the approver role, and records the same
`contract_approved` audit entry. `amigo contract status` lists
every contract and whether it is approved.

## The lock

Every run checks, when it starts and again whenever it is resumed, that:

- the config's bytes, the parsed config and the target DDL match the last approval (a target DDL
  drafted after the contract must match its own approval);
- the task is the one approved with that config, with the same bytes.

If anything differs, New run shows why and links to the Review screen, and the CLI prints it:

```
amigo run: refused: configs/migration.toml changed after april approved it on 2026-12-22 10:41 UTC:
a person with the approver role approves it on the Review screen, or with `amigo contract approve migration`
```

A run that is resumed after its contract changed stops as `FAILED` with reason `contract_not_approved`.
Restoring the approved bytes makes the contract match again.

Adding a sensitive tag on the Admin page keeps the approval (a new approval is recorded, via `tags`):
a tag only hides more from the model. Removing a tag leaves the contract unapproved until an approver
approves it again.

Model evaluations (`amigo eval`) run without an approved contract, and such a run can never be cut
over.
