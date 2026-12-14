# CLAUDE.md

Rules for the coding agent working on Amigo. The full spec is in `PLAN.md`.

- Work one milestone at a time. Run the gate at the end of each milestone, report the result, and commit before starting the next one.
- `amigo/checker/` must not import from `amigo/agent/`, and the agent must not import from the checker. Add a test that fails if either import appears.
- Only `amigo/engine/` may write to `app_next`, `amigo_landing` and `amigo_meta` in the target, with one exception: `amigo/cutover/` may update `amigo_meta.runs.status`, in the same transaction as its schema rename. Only `amigo/cutover/` may rename or drop the `app`, `app_prev` and `app_next` schemas outside a run. Add a test that fails if any other module uses the target's write connection.
- The checker always reads the real source database, never landing tables.
- Never weaken, skip or delete a checker or engine test to make a gate pass. If a test seems wrong, stop and explain why.
- Never pull a whole table into Python memory. Stream with `COPY` and hash in SQL.
- Every read connection uses `amigo_reader`, which has SELECT-only grants. Read-only access must be enforced by the database, never just by naming or a session setting.
- The agent must never read `configs/` or the checker's column mapping. It gets only the two schemas (through `read_schema`) and the task description, passed in as text. The agent package does no file I/O. Add a test that fails if the agent's tools can reach `configs/`.
- Keep secrets in `.env` (not committed). Commit a `.env.example`.
- Keep the checker's functions small and readable. Each check should be easy to explain in an interview.
