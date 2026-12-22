# Getting started

This page takes you from nothing to a signed-in Amigo, then to your first dry run.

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
3. You are signed in as the first admin, with every role.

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

## 5. Your first dry run

1. Copy `.env.example` to `.env` and fill in the connection strings. Use
   read-only roles for reading.
2. Describe your tables in `configs/migration.toml` and the target's DDL in
   `ddl/`.
3. Write every rule the config checks into `tasks/migration.md`.
4. Start a dry run from the **New run** page, or run `amigo run --dry-run`. A
   dry run loads a sample into staging and checks it; the target isn't touched.

To see the whole flow first on sample data, try [the demo](demo.md).
