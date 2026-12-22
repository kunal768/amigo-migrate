Migrate the legacy schema to the new application schema.

For each target table, write one SQL statement that reads one chunk of rows
from `amigo_landing.<source table>` (same columns as the source table) and
inserts the converted rows into `app_next.<target table>`.

Every rule below is checked, chunk by chunk and for the whole table. State
every rule your checker config enforces: the agent can't see the config.

Chunks
- Restrict each statement to exactly `id >= :lo AND id < :hi` on the source
  key: the lower bound is inclusive, the upper bound exclusive.
- Every source row must end up in the target exactly once. Keep each row's `id`.

Accounts
- `email` is copied exactly as it is.
- `created_at` in the source is a UTC wall-clock time stored without a zone;
  the target stores the instant (timestamptz).
