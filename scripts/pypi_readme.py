"""Rewrite README.md's repo-relative links for PyPI.

PyPI shows the README as the project page, where a link like docs/config.md or an
image like docs/media/demo.gif has no repository to resolve against. The release
workflow runs this before building, so the published description points at GitHub
at the release's own tag (or commit): pages and folders at github.com, images at
raw.githubusercontent.com, which PyPI displays.

    python scripts/pypi_readme.py --ref v0.2.0            # rewrite README.md in place
    python scripts/pypi_readme.py --ref main --stdout     # print instead
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

REPO = "kunal768/amigo-migrate"
IMAGE_SUFFIXES = (".png", ".gif", ".jpg", ".jpeg", ".svg", ".webp")
# A markdown link or image target, and an HTML src/href attribute.
MD_TARGET = re.compile(r"(\]\()([^)\s]+)(\))")
HTML_ATTR = re.compile(r'((?:src|href)=")([^"]+)(")')


def absolute(target: str, ref: str, root: Path) -> str:
    """The GitHub URL for a repo-relative target; other targets unchanged."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith(("#", "/", "//")):
        return target
    path, _, anchor = target.partition("#")
    path = path.removeprefix("./")
    if path.lower().endswith(IMAGE_SUFFIXES):
        url = f"https://raw.githubusercontent.com/{REPO}/{ref}/{path}"
    else:
        kind = "tree" if path.endswith("/") or (root / path).is_dir() else "blob"
        url = f"https://github.com/{REPO}/{kind}/{ref}/{path.rstrip('/')}"
    return f"{url}#{anchor}" if anchor else url


def rewrite(text: str, ref: str, root: Path) -> str:
    def sub(m: re.Match[str]) -> str:
        return m.group(1) + absolute(m.group(2), ref, root) + m.group(3)

    return HTML_ATTR.sub(sub, MD_TARGET.sub(sub, text))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", required=True, help="tag, branch or commit the links point at")
    ap.add_argument("--stdout", action="store_true", help="print instead of rewriting README.md")
    args = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    readme = root / "README.md"
    out = rewrite(readme.read_text(encoding="utf-8"), args.ref, root)
    if args.stdout:
        print(out, end="")
    else:
        readme.write_text(out, encoding="utf-8")


if __name__ == "__main__":
    main()
