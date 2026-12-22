# amigo-check: the checker in Go

A second, independent implementation of Amigo's checker. It reads the same checker config and writes the
same JSON report as `amigo verify`, on read-only connections, so it can check a migration on a machine
with no Python, and it gives a second opinion on the Python checker: both must agree on the correct
transforms and on every planted bug. `tests/test_go_checker.py` runs them side by side on the same data
and compares the reports check by check, sample rows included.

    cd checker-go && go build -o amigo-check .
    SOURCE_DSN=... TARGET_READ_DSN=... ./amigo-check --config ../configs/demo.toml --schema app \
        --quarantine-table amigo_meta.rejected_rows --run-id <engine run id> --output report.json

Exit status 0 means every check passed, 1 that a check failed, 2 that it refused to run (a role that can
write, a missing table) or couldn't. Releases attach prebuilt binaries for Linux and macOS.

It asks Postgres the same questions as the Python checker (the SQL in `sql.go` is built exactly like
`amigo/checker/queries.py`), and does the rest itself: planning the chunks, comparing digests, whole-table
counts, invariants, sample rows and quarantine key lists. Postgres sources only, like `amigo verify`.
