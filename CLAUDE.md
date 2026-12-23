# CLAUDE.md

Rules for the coding agent working on Amigo. The full spec is in `PLAN.md`.

- Work one milestone at a time. Run the gate at the end of each milestone, report the result, and commit before starting the next one.
- `amigo/checker/` must not import from `amigo/agent/`, and the agent must not import from the checker. Add a test that fails if either import appears.
- `amigo/drafter/` drafts migration contracts. It must not import from `amigo/agent/` or from `amigo/checker/` internals: the only checker module it may import is `amigo/checker/config.py`, to validate a draft against the Config model. Neither `amigo/agent/` nor `amigo/checker/` may import from `amigo/drafter/`. The drafter does no file I/O; the CLI and API write what it returns. Add a test that fails if any of these imports appears.
- Only `amigo/engine/` may write to `app_next`, `amigo_landing` and `amigo_meta` in the target, with one exception: `amigo/cutover/` may update `amigo_meta.runs.status`, in the same transaction as its schema rename. Only `amigo/cutover/` may rename or drop the `app`, `app_prev` and `app_next` schemas outside a run. Add a test that fails if any other module uses the target's write connection.
- The checker always reads the real source database, never landing tables.
- Never weaken, skip or delete a checker or engine test to make a gate pass. If a test seems wrong, stop and explain why.
- Never pull a whole table into Python memory. Stream with `COPY` and hash in SQL.
- Every read connection uses `amigo_reader`, which has SELECT-only grants. Read-only access must be enforced by the database, never just by naming or a session setting.
- The agent must never read `configs/` or the checker's column mapping. It gets only the two schemas (through `read_schema`) and the task description, passed in as text. The agent package does no file I/O. Add a test that fails if the agent's tools can reach `configs/`.
- A draft has two parts: a checker config (`configs/<name>.draft.toml`, hidden from the transform agent like every file in `configs/`) and a task description (`tasks/<name>.draft.md`, the only part the transform agent sees). A drafted config counts as a config from `configs/` for every rule here, including the test that fails when one of its mapping expressions appears in a prompt.
- A column the drafter proposes as sensitive is treated as tagged from the moment the draft exists, in every later prompt, before any person approves the draft. Only an approver can remove a drafted sensitive tag, and the removal is audited.
- A run uses only an approved contract whose hash matches its approval record, including on resume.
- Nothing under `bench/reference/` reaches any prompt, the drafter's or the transform agent's. Add a test that fails if a mapping expression or invariant from a reference contract appears in a prompt.
- Model calls go only through `amigo/models/`. No provider SDK is imported anywhere; the one adapter speaks the OpenAI-compatible HTTP API. Nothing outside `amigo/models/` knows which provider is behind an endpoint.
- API keys are never written to any file. `configs/models.toml` names an environment variable; the key is read from it at call time.
- Nothing reaches a model adapter without passing through `amigo/orchestrator/feedback.py`, which applies the run's data-exposure policy. Tagged columns are always masked, and tables with tagged columns may only go to endpoints marked `internal`. Tests must fail if a raw value of a tagged column, or any mapping expression from `configs/`, appears in any prompt.
- MigrationBench is the one exception to "tables with tagged columns may only go to endpoints marked `internal`", and only for the datasets in `bench/datasets/` (public sample data and Amigo's synthetic demo, none of it about real people). When `amigo bench` runs one of them on an endpoint not marked `internal`, it drops the sensitive tags from that run's contract (reference or drafted) in memory, never in a file, and records `tags_stripped: true` and the reason in the result file. Sensitive-tag recall is still graded against the real tags. Nothing else drops a tag this way: a test fails if a run started outside `amigo bench`, or on any other dataset, uses a contract with its tags stripped, or if a bench run on an `internal` endpoint strips them. Mapping expressions from `configs/` and anything under `bench/reference/` still never reach a prompt.
- The drafter's model calls also go only through `amigo/models/` and `feedback.py`. Its prompt holds the schemas, the profile (through `feedback.py`) and the person's goal, and no raw value from the source except the min and max of columns that are neither tagged nor personal-looking, as the stripped profile allows. Add a test that fails on any other source value in a drafter prompt, and on any min or max of a tagged or personal-looking column.
- A source profile reaches a model only through `feedback.py`. "Tables with tagged columns may only go to endpoints marked `internal`" covers table data. A profile of such a table may go to an endpoint not marked `internal` only in stripped form:
  - Tagged columns, and columns whose names look personal (email, phone, name, address, birth date), appear with name and type only: no NULL rate, min, max, distinct count, length or shape stats, and no top values.
  - Other columns keep their stats.
  - Top values go only to `internal` endpoints.
  - The personal-looking name patterns live in one place, `amigo/personal.py`; nothing else defines its own list.
  - Add a test that fails if any stat of a tagged or personal-looking column reaches a prompt for an endpoint not marked `internal`.
- The prompt prefix (system prompt, tool definitions, schemas, task description) contains nothing that changes per run or per attempt. A test checks that it is byte-identical across attempts.
- Every user action goes into the audit log with the user and role (M4).
- The API lives under `/api` and is same-origin with the UI; never add CORS. Cookie-authenticated mutating requests require `X-Amigo-Request: 1`.
- API responses never contain a raw value of a tagged column, for any role. A test must fail if one does. The one exception is the reveal endpoints (`POST /api/runs/{id}/reveal`, `POST /api/verifications/{id}/reveal`): they return one sample row's tagged values only to a role an admin listed in `reveal_roles` (empty by default), audit every reveal and refusal, and change nothing a model can see.
- A run uses only the config snapshot taken when it started (checker config, endpoint, task), including on resume.
- The stub model server is reachable only through test-only or demo-only endpoint configs (`tests/fixtures/`, `demo/`), never `configs/models.toml`. Only stub endpoints (`stub = true`) can run the sabotage demo.
- Keep secrets in `.env` (not committed). Commit a `.env.example`.
- Keep each check small and readable.
