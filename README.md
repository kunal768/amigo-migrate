# Amigo

A harness for AI-written data migrations. Work in progress; see `PLAN.md`.

## Current limits

- **The first/last name split isn't checked.** The checker verifies that
  `first_name` and `last_name`, joined with a space, equal the source
  `full_name`, so nothing is lost or truncated. It doesn't check where the
  split happens: "José María / García" and "José / María García" both pass.
  The only check on the split itself is that a non-empty `full_name` never
  produces an empty `first_name`.
- **The source must not change during a run.** Each chunk is copied, and later
  checked, against the source as it is at that moment. Rows written to the
  source after their chunk has been copied are missed, and the final check
  will report them as mismatches. A live source needs change data capture
  (CDC), which is listed under "Later" in `PLAN.md`.
