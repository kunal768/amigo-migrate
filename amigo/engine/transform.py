"""Transforms: validate SQL placeholders and bind them for psycopg, and check Python transforms.

A SQL transform is one SQL statement per target table, written against
`amigo_landing.<table>` and writing into `app_next.<table>`. It must restrict
itself to one chunk with `:lo` and `:hi` on the driving table's key, and may
use `:run_id` (for quarantine rows).

A Python transform starts with the line `# amigo: python` and defines
`transform(rows)`; amigo/engine/sandbox.py runs it, one chunk at a time.
"""

import ast
import re

PLACEHOLDER = re.compile(r"(?<![:\w]):(lo|hi|run_id)\b")  # not `::cast`, not `x:lo`
REQUIRED = {"lo", "hi"}


MARKER = "# amigo: python"  # the first line of a Python transform (amigo/engine/sandbox.py runs those)
MAX_CODE_BYTES = 64_000


class TransformError(ValueError):
    pass


def placeholders(sql: str) -> set[str]:
    return set(PLACEHOLDER.findall(sql))


def validate(sql: str) -> str:
    """Reject a transform that can't be restricted to one chunk."""
    missing = REQUIRED - placeholders(sql)
    if missing:
        raise TransformError(f"transform is missing placeholder(s): {', '.join(sorted(':' + m for m in missing))}")
    return sql


def bind(sql: str) -> str:
    """`:lo` -> `%(lo)s` etc., escaping literal `%` so psycopg leaves it alone."""
    return PLACEHOLDER.sub(lambda m: f"%({m.group(1)})s", validate(sql).replace("%", "%%"))


def is_python(transform: str) -> bool:
    return transform.lstrip().startswith(MARKER)


def check_code(code: str) -> None:
    """Static checks before anything runs: size, syntax, and a top-level `def transform(rows)`.
    Raises ValueError with a one-line reason."""
    if not is_python(code):
        raise ValueError(f"a Python transform must start with the line `{MARKER}`")
    if len(code.encode()) > MAX_CODE_BYTES:
        raise ValueError(f"the Python transform is longer than {MAX_CODE_BYTES} bytes")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise ValueError(f"Python syntax error at line {exc.lineno}: {exc.msg}") from None
    fns = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "transform"]
    if not fns:
        raise ValueError("the Python transform must define a top-level function `transform(rows)`")
    if len(fns[0].args.args) != 1:
        raise ValueError("`transform` must take exactly one argument: the chunk's rows")
