# Python transforms

Most transforms are one SQL statement per table. Some changes are awkward in SQL: parsing free text,
cleaning up addresses, decoding a legacy format. For those, a table can allow a transform written in
Python. It runs in a locked-down Docker container, one chunk at a time, and the checker checks its
output exactly as it checks a SQL transform's.

## Allowing it

Python is off unless the checker config allows it for a table:

```toml
[[tables]]
name = "customers"
transform_languages = ["sql", "python"]
```

Say so in the task description too ("customers may be written in Python"), because the agent reads
the task, never the config. The engine refuses a Python transform for a table that doesn't allow it,
and the agent is only offered Python for those tables.

The server, or the machine that runs `amigo run`, needs Docker and the sandbox image
(`python:3.12-slim` by default, `AMIGO_SANDBOX_IMAGE` to change it). Pull it once with
`docker pull python:3.12-slim`. The Amigo container image has no Docker inside it, so to use Python
transforms there, run Amigo where it can reach a Docker daemon.

## The contract

A Python transform is a module whose first line is `# amigo: python` and which defines
`transform(rows)`:

```python
# amigo: python
def transform(rows):
    for r in rows:                       # one dict per source row of the chunk, in key order
        first, _, rest = r["full_name"].partition(" ")
        if not first:
            yield reject(r["id"], "empty_name")  # set the source row aside in quarantine
            continue
        yield {                          # one dict per target row: target column -> value
            "id": r["id"],
            "first_name": first,
            "last_name": rest or None,
            "created_at": r["created_at"] + " America/New_York",
        }
```

- **In:** each source row as a dict of column name to value. Values come as JSON: numbers, strings,
  booleans and null. Timestamps, dates, numerics and UUIDs come as text (timestamps in ISO 8601).
- **Out:** a dict per target row. A column you leave out loads as NULL; a column the target table
  doesn't have stops the chunk. Values go to Postgres as text, so a timestamp string with a zone
  name (`"2024-03-10T02:30:00 America/New_York"`) is resolved by Postgres itself, daylight-saving
  gaps and overlaps included.
- **Quarantine:** `reject(key, reason)` records the source row in the quarantine table instead.
- **Only this chunk:** the code sees no database and no other table. A rule that needs another table,
  such as "an order whose customer doesn't exist goes to quarantine", stays in SQL.
- The standard library is there; nothing else is installed.

Rows stream into the container and back out into `COPY` as JSON lines, so neither side ever holds a
whole chunk, let alone a table. The chunk ledger, resume and fail-fast work as they do for SQL.

## The sandbox

Each chunk runs in a new container:

| Limit | Value |
| --- | --- |
| Network | none (`--network none`) |
| Files | read-only root filesystem; a 16 MB `/tmp` that can't run programs; nothing of the host mounted |
| User | `65534` (nobody), all capabilities dropped, no privilege escalation |
| Memory | 256 MB, no swap |
| CPU | one core |
| Processes | 64 |
| Time | 120 seconds per chunk (`AMIGO_SANDBOX_TIMEOUT_S`) |
| Environment | only `PYTHONDONTWRITEBYTECODE`: none of Amigo's settings or secrets |

A transform that tries to reach the network, write a file, run a program, use too much memory or run
too long fails its chunk with a one-line reason, like a SQL error. Error messages go to the ledger and
to the model with every quoted value replaced by `<value>` (column names stay), because a quoted value
could belong to a tagged column. What the code prints is never passed on.

## When to use it

Use SQL when you can: it runs in the database, next to the data, and is faster. Use Python for logic
that needs a real programming language and only the row in front of it. A table can be written in
SQL in one run and Python in another; the checker doesn't care which.
