# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's private
vulnerability reporting: open the repository's **Security** tab and choose
**Report a vulnerability**, or go to
<https://github.com/kunal768/amigo-migrate/security/advisories/new>.

Don't open a public issue, pull request or discussion for a vulnerability.

Include what you can of:

- the version or commit you tested,
- what an attacker can do, and what access they need first (none, a viewer
  account, an operator account, and so on),
- steps or a small script that reproduces it.

You'll get an acknowledgement within a week. Once a fix is ready, it is
released with a GitHub security advisory that credits you, unless you'd
rather not be named.

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |
| Earlier | No |

## Scope

In scope:

- The API and web UI: authentication, sessions, API tokens, role checks,
  separation of duties, the CSRF header requirement, and the audit log.
- Data exposure: a raw value of a column tagged as sensitive reaching a model
  prompt or an API response, or a table with tagged columns being sent to an
  endpoint marked `external`.
- The agent reaching anything beyond its two tools, for example reading
  `configs/`, the checker's mapping or files, or getting write access to a
  database.
- Database access: a read connection that can write, or a module other than
  the engine and cutover writing to the target.
- Prompt injection through migrated data that changes what Amigo does beyond
  producing a wrong transform (a wrong transform is expected to be caught by
  the checker).
- API keys or passwords being written to files, logs or API responses.

Out of scope:

- The demo setup (`make demo`, `demo/`, `tests/fixtures/`) and the default
  development passwords in `.env.example`, which are for the local Docker
  containers only.
- Running the server on a public address without TLS or secure cookies; the
  server warns about this at startup.
- Vulnerabilities in third-party models, model servers or gateways.
- Denial of service through very large migrations or model budgets.

The security model is described in [docs/security.md](docs/security.md).
