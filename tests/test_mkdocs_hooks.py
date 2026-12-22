"""The docs site's hook: links that leave docs/ point at the file on GitHub; others are unchanged."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("mkdocs_hooks", ROOT / "scripts" / "mkdocs_hooks.py")
hooks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hooks)


def page(src_uri: str):
    return SimpleNamespace(file=SimpleNamespace(src_uri=src_uri))


def test_links_outside_docs_go_to_github_and_the_rest_stay():
    md = "[plan](../PLAN.md#m4) [cfg](config.md) [ref](reference/api.md) [web](https://example.org) [up](../README.md)"
    out = hooks.on_page_markdown(md, page("design.md"))
    assert "](https://github.com/kunal768/amigo-migrate/blob/main/PLAN.md#m4)" in out
    assert "](https://github.com/kunal768/amigo-migrate/blob/main/README.md)" in out
    assert "](config.md)" in out and "](reference/api.md)" in out and "](https://example.org)" in out


def test_a_reference_page_link_back_into_docs_stays_relative():
    assert hooks.on_page_markdown("[c](../config.md)", page("reference/cli.md")) == "[c](../config.md)"
