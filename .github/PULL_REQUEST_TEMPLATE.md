<!-- Thanks for the change. The checklist below is what a reviewer will look for; CONTRIBUTING.md explains each item. -->

Before:

After:

How:

Closes #

## Checklist

- [ ] Tests cover the change, and they fail without it
- [ ] `uv run pytest -q`, `uv run ruff check .` and `make test-ui` pass locally (CI runs them, with the API gate and Playwright)
- [ ] No checker or engine test was weakened, skipped or deleted (if one had to change, the PR says why)
- [ ] The boundaries in `CLAUDE.md` still hold (checker and agent don't import each other, only the engine writes to the target, no raw tagged values in prompts or API responses)
- [ ] `CHANGELOG.md` has an entry under Unreleased for anything a user would notice
- [ ] Docs updated (README, `docs/`) if behavior or a setting changed
- [ ] Screenshots or recordings, if any, use synthetic demo data only
