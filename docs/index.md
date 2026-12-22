# Amigo

Amigo runs data migrations that a language model writes and plain code checks.
Rows load in chunks into a shadow copy of the target, every chunk is compared
with the source by counts and hashes computed in the database, and nothing goes
live until the checks pass and a person approves the cutover. If anything is
off, the live data is never touched.

![A run waiting for approval](images/run-awaiting-approval.png)

## Where to start

- **[Getting started](getting-started.md):** install, create a project, set up
  the first admin and start a dry run.
- **[The demo](demo.md):** the whole flow on sample data, with a mistake that
  gets caught. `make demo` in a checkout; no API key needed.
- **[Projects and configuration](config.md):** every file in a project and
  every setting.

## Guides

- [Connecting models](models.md): local, hosted and paid endpoints, budgets.
- [Verify mode](verify.md): check a migration that another tool loaded.
- [MongoDB sources](mongodb.md): documents into Postgres tables.
- [Python transforms](python-transforms.md): for logic that's awkward in SQL,
  run in a locked-down container.
- [Evaluating models](eval-suite.md): measure how often a model writes
  transforms that pass.

## Background

- [Security](security.md): roles, sign-in, tagged columns, what a model sees.
- [Design decisions](design.md): why Amigo works the way it does.
- [Model results](evaluation.md): published evaluation runs.
- Reference: [command line](reference/cli.md), [HTTP API](reference/api.md),
  [roles](reference/roles.md), generated from the code.
