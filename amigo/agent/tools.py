"""The agent's two tools, and strict validation of every call the model makes.

Neither tool takes a path or touches a file: read_schema accepts exactly
"source" or "target", submit_transform accepts a known table and SQL text.
"""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from amigo.engine.transform import MARKER, TransformError, check_code, is_python, validate
from amigo.models import ToolCall, ToolSpec


class Malformed(ValueError):
    """The call doesn't match its schema (bad JSON, wrong fields or types, unknown tool)."""


class Rejected(ValueError):
    """The call is well-formed but its content isn't acceptable (e.g. no :lo / :hi)."""


class ReadSchemaArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    side: Literal["source", "target"]


class SubmitTransformArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table: str
    sql: str
    language: Literal["sql", "python"] = "sql"  # offered only when the run allows Python for some table

    def text(self) -> str:
        """The stored transform: Python code always starts with the marker line."""
        return as_python(self.sql) if self.language == "python" else self.sql


def as_python(code: str) -> str:
    return code if is_python(code) else f"{MARKER}\n{code.lstrip()}"


def tool_specs(tables: list[str], python_tables: list[str] | None = None) -> list[ToolSpec]:
    submit = {"table": {"type": "string", "enum": list(tables)}, "sql": {"type": "string"}}
    description = ("Submit the SQL transform for one target table. One INSERT statement that reads "
                   "amigo_landing.<source table> restricted to `id >= :lo AND id < :hi` and writes "
                   "app_next.<table>. Call once per table; a later call replaces an earlier one.")
    if python_tables:
        submit["language"] = {"type": "string", "enum": ["sql", "python"]}
        description += (f" For {', '.join(python_tables)} you may set language to python and put the Python "
                        "module (defining transform(rows)) in `sql` instead.")
    return [
        ToolSpec(
            name="read_schema",
            description="Return the schema of one side of the migration: 'source' (legacy) or 'target' (app).",
            parameters={"type": "object", "additionalProperties": False, "required": ["side"],
                        "properties": {"side": {"type": "string", "enum": ["source", "target"]}}},
        ),
        ToolSpec(
            name="submit_transform",
            description=description,
            parameters={"type": "object", "additionalProperties": False, "required": ["table", "sql"],
                        "properties": submit},
        ),
    ]


def parse_call(call: ToolCall, tables: list[str],
               python_tables: list[str] | None = None) -> ReadSchemaArgs | SubmitTransformArgs:
    """Validate one tool call against its schema. Raises Malformed or Rejected."""
    try:
        raw = json.loads(call.arguments or "{}")
    except json.JSONDecodeError as exc:
        raise Malformed(f"arguments for {call.name!r} are not valid JSON: {exc.msg}") from exc
    if not isinstance(raw, dict):
        raise Malformed(f"arguments for {call.name!r} must be a JSON object")
    model = {"read_schema": ReadSchemaArgs, "submit_transform": SubmitTransformArgs}.get(call.name)
    if model is None:
        raise Malformed(f"unknown tool {call.name!r}; the tools are read_schema and submit_transform")
    try:
        args = model.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors())
        raise Malformed(f"{call.name}: {problems}") from exc
    if isinstance(args, SubmitTransformArgs):
        check_submission(args.table, args.text(), tables, python_tables)
    return args


def check_submission(table: str, sql: str, tables: list[str], python_tables: list[str] | None = None) -> None:
    if table not in tables:
        raise Malformed(f"unknown table {table!r}; expected one of {tables}")
    if is_python(sql):
        if table not in (python_tables or []):
            raise Rejected(f"Python transforms aren't allowed for {table}; submit SQL")
        try:
            check_code(sql)
        except ValueError as exc:
            raise Rejected(str(exc)) from exc
        return
    if (n := count_statements(sql)) != 1:
        raise Rejected(f"the transform for {table} has {n} SQL statements; submit exactly one statement per table. "
                       "Every write for a table (including quarantine rows) goes in that one statement, "
                       "as a data-modifying CTE.")
    try:
        validate(sql)
    except TransformError as exc:
        raise Rejected(str(exc)) from exc


_SQL_TOKENS = re.compile(r"""
      --[^\n]*                      # line comment
    | /\*.*?\*/                     # block comment (not nested)
    | '(?:[^']|'')*'                # string literal
    | E'(?:[^'\\]|\\.|'')*'          # escape string
    | "(?:[^"]|"")*"                # quoted identifier
    | (\$[A-Za-z_]*\$).*?\1          # dollar-quoted string
    | (;)                           # a statement separator
""", re.VERBOSE | re.DOTALL | re.IGNORECASE)


def count_statements(sql: str) -> int:
    """Statements separated by `;` outside comments, strings and quoted identifiers.
    A trailing `;` and empty statements don't count."""
    parts, start = [], 0
    for m in _SQL_TOKENS.finditer(sql):
        if m.group(2):
            parts.append(_strip_sql(sql[start:m.start()]))
            start = m.end()
    parts.append(_strip_sql(sql[start:]))
    return sum(1 for p in parts if p)


def _strip_sql(text: str) -> str:
    """The text with comments and whitespace removed (strings kept)."""
    return re.sub(r"--[^\n]*|/\*.*?\*/", "", text, flags=re.DOTALL).strip()
