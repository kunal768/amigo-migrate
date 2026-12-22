# Design decisions

- **COPY, not a foreign data wrapper.** Each chunk is streamed out of the
  source with `COPY` and into a landing table in the target. This needs no
  extension on either database, works across networks where the target
  can't reach the source, and gives a clear unit of work to record, retry
  and verify.
- **The checker never uses a model.** It is plain SQL and small Python
  functions, so a check can be read and explained, and a model that writes a
  wrong transform can't also write a check that accepts it.
- **The mapping is hidden from the agent.** The checker's column mapping says
  how each target column derives from the source. If the agent could read
  it, it could copy the expected answer instead of working it out, and a
  passing check would prove less.
- **The task description must state every rule the checker enforces.**
  Because the agent can't see the mapping, a rule the checker enforces but
  the task doesn't mention would be an unfair test. `tasks/demo.md` lists
  each one, and tests check that transforms which follow the task, in any
  of the ways it allows, pass.
- **Sample runs load a slice, chosen per table.** Each table's `sample`
  setting in the checker config decides what a sample run loads into
  staging. `"edges"` loads the first, middle and last chunks. `"full"` loads
  every chunk, for a parent table that the child transforms look up.
  `"referenced"` loads only the parent rows that the sampled child chunks
  point at, named with `referenced_by`, for a parent too large to load in
  full:

  ```toml
  sample = "referenced"
  referenced_by = [{ table = "orders", column = "customer_id" }]
  ```

  The checker then compares those rows with the same rows in the source.
  The trade-off is that a mistake that only affects parent rows nobody in the
  sample points at shows up at the full load's checks instead of the sample's.
  The demo keeps `customers` on `"full"` for that reason.
- **Shadow schema and rename.** Loading into `app_next` and renaming schemas
  makes the cutover a single transaction and keeps the old data as
  `app_prev` for rollback until someone discards it.

The full specification, including the reasoning behind each milestone, is in
[PLAN.md](../PLAN.md).
