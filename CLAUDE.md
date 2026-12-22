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
- Model calls go only through `amigo/models/`. No provider SDK is imported anywhere; the one adapter speaks the OpenAI-compatible HTTP API. Nothing outside `amigo/models/` knows which provider is behind an endpoint.
- API keys are never written to any file. `configs/models.toml` names an environment variable; the key is read from it at call time.
- Nothing reaches a model adapter without passing through `amigo/orchestrator/feedback.py`, which applies the run's data-exposure policy. Tagged columns are always masked, and tables with tagged columns may only go to endpoints marked `internal`. Tests must fail if a raw value of a tagged column, or any mapping expression from `configs/`, appears in any prompt.
- The prompt prefix (system prompt, tool definitions, schemas, task description) contains nothing that changes per run or per attempt. A test checks that it is byte-identical across attempts.
- Every user action goes into the audit log with the user and role (M4).
- The API lives under `/api` and is same-origin with the UI; never add CORS. Cookie-authenticated mutating requests require `X-Amigo-Request: 1`.
- API responses never contain a raw value of a tagged column, for any role. A test must fail if one does. The one exception is the reveal endpoints (`POST /api/runs/{id}/reveal`, `POST /api/verifications/{id}/reveal`): they return one sample row's tagged values only to a role an admin listed in `reveal_roles` (empty by default), audit every reveal and refusal, and change nothing a model can see.
- A run uses only the config snapshot taken when it started (checker config, endpoint, task), including on resume.
- The stub model server is reachable only through test-only or demo-only endpoint configs (`tests/fixtures/`, `demo/`), never `configs/models.toml`. Only stub endpoints (`stub = true`) can run the sabotage demo.
- Keep secrets in `.env` (not committed). Commit a `.env.example`.
- Keep each check small and readable.
