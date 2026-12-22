"""MkDocs hook: links from docs/ to files elsewhere in the repository (../PLAN.md, ../tasks/demo.md)
have no page on the docs site, so they point at the file on GitHub instead."""

from __future__ import annotations

import posixpath
import re

REPO = "https://github.com/kunal768/amigo-migrate"
LINK = re.compile(r"(\]\()([^)\s#]+)(#[^)\s]*)?(\))")


def outside_docs(page_path: str, target: str) -> str | None:
    """The repo path a relative link resolves to, if it leaves docs/; else None."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith("/"):
        return None
    resolved = posixpath.normpath(posixpath.join("docs", posixpath.dirname(page_path), target))
    return None if resolved.startswith("docs/") or resolved == "docs" else resolved


def on_page_markdown(markdown: str, page, **_) -> str:
    def sub(m: re.Match[str]) -> str:
        path = outside_docs(page.file.src_uri, m.group(2))
        if path is None:
            return m.group(0)
        return f"{m.group(1)}{REPO}/blob/main/{path}{m.group(3) or ''}{m.group(4)}"

    return LINK.sub(sub, markdown)
