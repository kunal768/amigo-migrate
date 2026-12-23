# Contributing

## How a change gets in

1. Open an issue first for anything bigger than a small fix, so the approach
   can be agreed before code is written. The issue forms ask for what's needed.
2. Work on a branch and open a pull request against `main`. The pull request
   template has the checklist a reviewer goes through.
3. CI must pass. On every push and pull request it runs:
   - **Lint**: Ruff, oxlint, the TypeScript type check, and a parse check of
     the shell scripts.
   - **Python, Vitest and Playwright**: the Python suite on a 0.1-size seed,
     the API gate (`scripts/check_api.sh`: a real server, the stub model and
     curl, from login to cutover and rollback), the UI unit tests, the UI
     build and the browser tests.
4. The maintainer reviews (see `.github/CODEOWNERS`) and merges. `main` is
   protected: changes reach it only through a pull request with green checks.

A nightly workflow (`.github/workflows/nightly.yml`) runs the seed gate, the
whole Python suite and the API gate on the full ~1.1M-row seed in Docker, then
loads the MigrationBench datasets and runs `make bench-reference`. Run it by hand from the Actions tab before a release. Dependabot opens weekly
updates for Python, npm and GitHub Actions dependencies; they go through the
same checks.

## Setup

You need Docker, [uv](https://docs.astral.sh/uv/) and Node 22 or later.

    cp .env.example .env              # local development passwords only
    docker compose up -d --wait       # source, staging and target Postgres 17
    uv sync                           # Python dependencies
    cd frontend && npm ci && cd ..    # UI dependencies

`make demo` does all of this and starts a demo run; `make demo-reset` removes
the databases, their volumes and the demo state. `make help` lists every
target.

The source is seeded with about 1.1 million synthetic rows. For faster test
runs, build it smaller: run `make demo-reset`, then
`AMIGO_SEED_SCALE=0.1 docker compose up -d --wait`. The seed records its
scale on the source database, and tests read their expected values from the
source, so the suite passes at any scale. CI uses 0.1.

## Tests

    make test       # Python: checker, engine, agent, orchestrator, API (about 10 minutes at full size)
    make test-ui    # Vitest
    make e2e        # Playwright: run pages, screenshots with axe checks, the grid benchmark, the UI gate
    uv run ruff check .   # Ruff is pinned in the dev group, so local and CI agree

The Playwright tests start their own server (`scripts/e2e_server.py`), which
seeds runs through the real orchestrator, engine and checker with a scripted
model. Build the UI first (`make ui`); `make e2e` does this for you.

The grid benchmark (`frontend/e2e/bench.spec.ts`) requires first paint of a
10,000-chunk grid under 300 ms (median of three loads) and a p95 frame time
under 33 ms. CI records first paint in the job summary without failing on it
(`AMIGO_BENCH_FIRST_PAINT=report`), because shared runners vary too much;
the frame-time limit applies everywhere.

## Gates

    make gates      # scripts/check_seed.sh and scripts/check_api.sh

`check_seed.sh` deletes and rebuilds all three databases (`docker compose down
-v`), then checks the database roles (the read role has SELECT only) and the
seed: sizes, id gaps and the hard cases. It prints the data fingerprints at
the end; a rebuild must produce the same ones. It expects the full-size seed,
so run it without `AMIGO_SEED_SCALE`.

`check_api.sh` starts its own API server and stub model, then uses curl to
check permissions, separation of duties, the cutover and rollback, the audit
log and the config hash recorded on each run. It resets the development
target before and after.

Both must pass before a change is merged. CI runs the API gate on every push,
and the nightly workflow runs both at full size.

## Screenshots and recordings

`make e2e` writes a full screenshot set to `frontend/e2e/screenshots/`: every
page and run state in dark and light themes, at 1440 x 900 and 390 px wide,
with an axe report (`axe.json`). The images in `docs/images/` are a curated
copy; update them by copying from that folder when a page changes.

`make record` re-records the two README videos into `docs/media/` (needs
ffmpeg). Each must stay under 30 seconds and the GIFs under 5 MB.

Screenshots and recordings use synthetic demo data only. Don't commit
images of real data.

## Rules for changes

- **Checker and engine tests are never weakened, skipped or deleted to make a
  change pass.** If a test looks wrong, say why in the pull request and
  change it in a separate commit that explains the reason. Expected values in
  tests come from the source database or the seed parameters, never from the
  target, `app_next` or the engine's ledger.
- Fix the code, not the test, when a gate fails.
- The checker must not import from the agent, and the agent must not import
  from the checker. Tests enforce this, and the other boundaries listed in
  `CLAUDE.md`.
- Keep each check small and readable.
- No secrets in the repository. Keys are read from environment variables
  named in `configs/models.toml`.

## Docs

The docs live in `docs/` as Markdown, and `mkdocs.yml` turns them into a
website: `make docs` previews it at http://127.0.0.1:8001, and CI builds it
with `--strict`, so a broken link fails the Lint job. A new page goes in the
`nav` of `mkdocs.yml`. Links to files outside `docs/` point at GitHub on the
site (`scripts/mkdocs_hooks.py`). The site isn't published anywhere yet.

## Releasing

1. Merge a pull request that sets the new version in `pyproject.toml`,
   `amigo/__init__.py` and `uv.lock` and dates its section in
   `CHANGELOG.md`, and run the nightly workflow on `main` by hand.
2. Rehearse on TestPyPI: Actions > Release > Run workflow on `main`, with a
   version such as `0.3.1rc1` (TestPyPI, like PyPI, takes each version only
   once, so each rehearsal needs a new one; empty uses the version in
   `pyproject.toml`). It builds the wheel and sdist the way a release does,
   with README links pointed at GitHub for the PyPI page, and uploads them
   to test.pypi.org only. Then check the package installs and serves:

       python -m venv /tmp/amigo-try && . /tmp/amigo-try/bin/activate
       pip install --no-deps -i https://test.pypi.org/simple/ amigo-migrate==<version>
       python -c "import importlib.metadata as m; print('\n'.join(r.split(';')[0] for r in m.requires('amigo-migrate') if 'extra ==' not in r))" \
         | xargs pip install
       amigo --version && amigo init /tmp/amigo-proj

   Install Amigo alone from TestPyPI, then its dependencies from PyPI.
   Don't give pip both indexes at once: anyone can upload a package to
   TestPyPI, and a fake `fastapi` there was picked up that way once.
3. Publish a GitHub release with the tag `v<version>` on `main` and the
   changelog section as its notes. The release workflow checks the tag
   matches the version, uploads to PyPI, pushes the image to
   `ghcr.io/kunal768/amigo-migrate` and attaches the Go checker binaries.

Both indexes publish through trusted publishing, so no token is stored in
the repository. The one-time setup is a publisher for project
`amigo-migrate`, owner `kunal768`, repository `amigo-migrate`, workflow
`release.yml`, with environment `pypi` on pypi.org and `testpypi` on
test.pypi.org.

## Background

[PLAN.md](PLAN.md) is the full specification, written milestone by milestone,
and [CLAUDE.md](CLAUDE.md) holds the rules the coding agent that built Amigo
worked under. Together with the git history they explain why the code is the
way it is.
