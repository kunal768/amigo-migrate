# Getting started

This page takes you from nothing to a signed-in Amigo, then to your first dry run.

The flow, once it's set up: **goal → draft → review → approve → run → proof.** You describe the
migration; a model drafts the contract from the goal, the two schemas and a
[profile](profile.md) of the source; a person reviews it and a second person approves it; Amigo runs
it, dry run first; the checker, which never uses a model, proves the result before an approver cuts
over.

## 1. Install

Amigo needs Python 3.12 or later.

    pip install amigo-migrate

Or use the container image, `ghcr.io/kunal768/amigo-migrate`, as in step 3.

## 2. Create a project

A project is a folder that holds your checker config, model endpoints, the
target's DDL and a `.env` for connection strings. `amigo init` creates one with
every file documented:

    amigo init my-migration
    cd my-migration

[Projects and configuration](config.md) describes each file.

## 3. Start Amigo

    amigo serve

Or with Docker, from the folder that holds `my-migration`:

    docker run -p 8000:8000 -v "$PWD/my-migration:/project" \
      -v amigo-data:/data ghcr.io/kunal768/amigo-migrate

Open <http://127.0.0.1:8000>. The front page says what Amigo does and has a
button to sign in, or, on a new install, to set it up.

## 4. Create the first admin

There is no sign-up page. On a new install, while no account exists yet:

1. `amigo serve` prints a one-time **setup code** in its terminal, such as
   `K7QM-3XPT-9WHD`. With Docker it is in the container's output
   (`docker logs <container>` if it runs in the background).
2. In the browser, choose **Set up Amigo**, enter the code, and choose a
   username and a password of at least 12 characters.
3. You are signed in as the first admin, with every role, and Amigo opens the
   **Setup** page.

The code is how Amigo knows that the person creating the first admin is the
one who started the server. It works once, and each start of `amigo serve`
prints a new one until the first admin exists. After that, no code is printed
and the setup screen is gone for good.

On a machine with no browser, create the first admin in the terminal instead:

    amigo admin create-user --username you \
      --role admin --role operator --role approver --role viewer

## Accounts: once per install, not per run

You create the first admin once, when you set up an install. You don't create
accounts again for each migration run or each time you start the server.

- **Where accounts are kept.** Users, passwords (hashed) and sessions live in
  the install's state database, next to runs and the audit log:
  `amigo.sqlite` in the project folder, or the `amigo-data` volume (`/data`)
  with Docker. Restarting `amigo serve`, upgrading Amigo and starting new runs
  all keep them.
- **Signing in again.** A sign-in lasts 12 hours. After that you sign in again
  with the same username and password.
- **When you would set up again.** Only for a new install: a new project
  folder, a deleted `amigo.sqlite`, or a container started without the
  `amigo-data` volume. Keep that volume (or back up `amigo.sqlite`) to keep
  your accounts, runs and audit log.
- **Everyone else.** The admin adds people on the **Admin** page and gives
  each one only the roles they need. Nobody can add themselves.

## Roles

| Role | Can |
| --- | --- |
| `viewer` | Read runs, reports and the audit log. |
| `operator` | Start runs and dry runs, resume them. |
| `approver` | Approve a cutover, reject it, roll it back. |
| `admin` | Manage users, tokens, model endpoints, column tags and settings. |

Roles don't include each other, and by default the person who started a run
can't approve it. [Security](security.md) explains separation of duties and
how a one-person install turns it off.

## 5. Connect your databases and a model

The **Setup** page (also in the top bar) walks an admin through what a run
needs. Until it's done, the Runs page shows a checklist and **New run** stays
off, with the reason shown.

1. **Databases.** Amigo reads from PostgreSQL or MongoDB and writes to
   PostgreSQL. It needs three databases, which can live on one server:

   | Database | What it's for | Logins |
   | --- | --- | --- |
   | Source | the data you migrate; Amigo only reads it | one, read-only |
   | Staging | dry runs: a sample is loaded and checked here | a loader (can create schemas) and a checker (read-only) |
   | Target | where the data ends up, as a shadow copy until approval | a loader (can create schemas) and a checker (read-only) |

   Staging and the target have two logins so that the checker reads through
   one that can't write: a mistake in a transform can't change what the
   checker sees. For each database, enter the server once and the user and
   password of each login (or paste connection URLs), then **Save and test**.
   The test refuses a "read-only" login that can write. The source card is a
   MongoDB one when the checker config says `[source] kind = "mongodb"`.
2. **Model.** Pick the endpoint new runs use. **Test** sends it one short
   request and says whether it answered and whether it made a tool call. Add
   a model with a preset (Ollama, vLLM or another server you run, Claude, or
   another hosted API) and paste its API key if it needs one. Tables with
   sensitive columns only run on a model marked internal.
3. **Describe.** Write what the migration should do, in a sentence or two,
   and pick a model: it drafts the contract (tables, keys, column mappings,
   quarantine rules, invariants, sensitive tags) and the task description.
   See [Drafting a contract](drafting.md). If you'd rather write
   `configs/migration.toml` yourself, this step shows its tables or the error
   that stops it from loading; [Checker configs](config.md) says how.
4. **Approve.** Someone reviews the draft on the Review screen, and a second
   person with the approver role approves it. Runs use only an approved
   contract. See [Reviewing and approving](review.md).
5. **First run.** Starts a dry run.

Everything is saved in the project's `.env` (connections and API keys, file
mode 600) and `configs/models.toml`. Passwords and keys are never shown again,
and each change is in the audit log without them. Editing `.env` by hand and
restarting `amigo serve` still works.

The first time you open the Runs page, a short tour shows where everything
is. Replay it any time from **Help** (the ? icon in the top bar).

## 6. Your first dry run

1. Put the target's DDL in `ddl/`. If the target has no tables yet, skip this:
   the DDL is drafted after the contract ([Drafting the target DDL](target-ddl.md)).
2. Draft the contract (Setup's Describe step, or `amigo draft --goal "..."`),
   review it and have an approver approve it. Or write `configs/migration.toml`
   and `tasks/migration.md` yourself and approve them with
   `amigo contract approve migration`.
3. Start a dry run from the **New run** page, or run `amigo run --dry-run`. A
   dry run loads a sample into staging and checks it; the target isn't touched.

To see the whole flow first on sample data, try [the demo](demo.md).

## 7. The full run, the proof and the cutover

When the dry run passes, start a full run (**New run** with dry run off, or `amigo run`). The data
loads into a shadow schema on the target in chunks, each chunk checked against the real source as it
lands, then the final check runs every row count, content hash, quarantine set, invariant, index and
foreign key. The run waits for an approver, who cuts over on the run page (or with `amigo cutover`):
the shadow schema becomes the live one, and the old live schema is kept for a one-step rollback.
[Security](security.md) explains who may approve.

