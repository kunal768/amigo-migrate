"""The README that goes to PyPI has no repo-relative links left (scripts/pypi_readme.py)."""

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("pypi_readme", ROOT / "scripts" / "pypi_readme.py")
pypi_readme = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pypi_readme)


def test_cases():
    root = ROOT
    a = pypi_readme.absolute
    assert a("docs/config.md", "v1", root) == "https://github.com/kunal768/amigo-migrate/blob/v1/docs/config.md"
    assert a("docs/evaluation.md#results", "v1", root).endswith("/blob/v1/docs/evaluation.md#results")
    assert a("docs/reference/", "v1", root) == "https://github.com/kunal768/amigo-migrate/tree/v1/docs/reference"
    assert a("docs/media/x.gif", "v1", root) == "https://raw.githubusercontent.com/kunal768/amigo-migrate/v1/docs/media/x.gif"
    for kept in ("https://example.org/a.png", "#install", "mailto:a@b.c"):
        assert a(kept, "v1", root) == kept


def test_readme_has_no_relative_links_after_rewrite():
    text = pypi_readme.rewrite((ROOT / "README.md").read_text(encoding="utf-8"), "v9.9.9", ROOT)
    targets = [m.group(2) for m in pypi_readme.MD_TARGET.finditer(text)]
    targets += [m.group(2) for m in pypi_readme.HTML_ATTR.finditer(text)]
    assert targets, "expected links in README.md"
    relative = [t for t in targets if not re.match(r"^(https?:|mailto:|#)", t)]
    assert relative == []


def test_every_rewritten_path_exists():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for m in pypi_readme.MD_TARGET.finditer(text):
        target = m.group(2).partition("#")[0]
        if target and not re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) and not m.group(2).startswith("#"):
            assert (ROOT / target).exists(), f"README links to missing {target}"
