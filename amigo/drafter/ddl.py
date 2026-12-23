"""The target DDL drafter: for an empty target, a model drafts the CREATE TABLE statements an approved
contract needs; a person approves them on their own.

    tables = contract_tables(config)            # names and types from the approved contract
    result = draft_ddl(DdlInputs(note=..., task=..., tables=tables, ...), client, endpoint, check=...)
    result.files   # {"schema_file": "...", "indexes_file": "...", "constraints_file": "..."}

Like the contract drafter, this does no I/O. `check` is the caller's: it builds the files in a scratch
schema (amigo/engine/ddl.py, rolled back) and returns what is wrong with them. Before that, the files
must pass a static check here, on Postgres's own parse tree (pglast): only CREATE TABLE / TYPE ... AS
ENUM / INDEX, ALTER TABLE ... ADD or VALIDATE CONSTRAINT and COMMENT ON a table, column, type, index or
constraint; no schema-qualified names, no object id casts, no dollar quoting, no subqueries, no
transaction control, and no function calls but a few plain built-ins. The engine then runs exactly the
parsed statements, one at a time. The model never holds a connection.

The prompt holds target table and column names, compared types and keys from the contract, never a
mapping expression; the approved task; the source catalog; and the source profile through
amigo/orchestrator/feedback.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from pglast import ast
from pglast.parser import scan

from amigo import sqltext
from amigo.checker.config import Config
from amigo.drafter import ATTEMPTS, DraftError, _check_cost, _parse
from amigo.models import Completion, Endpoint, Message, ModelClient
from amigo.orchestrator import feedback

FILES = {"schema_sql": "schema_file", "indexes_sql": "indexes_file", "constraints_sql": "constraints_file"}
NAMES = {"schema_file": "schema.sql", "indexes_file": "indexes.sql", "constraints_file": "constraints.sql"}
# What each file may hold, statement by statement: the parse tree's statement types (pglast, Postgres's
# own parser). A COMMENT may name only what the files create: a table, column, type, index or constraint.
ALLOWED = {
    "schema_file": ("CreateEnumStmt", "CreateStmt", "CommentStmt"),
    "indexes_file": ("IndexStmt", "CommentStmt"),
    "constraints_file": ("AlterTableStmt", "CommentStmt"),
}
COMMENT_ON = {"OBJECT_TABLE": 1, "OBJECT_INDEX": 1, "OBJECT_COLUMN": 2, "OBJECT_TABCONSTRAINT": 2, "OBJECT_TYPE": 1}
ALTER_TABLE = {"AT_AddConstraint", "AT_ValidateConstraint"}
INDEX_METHODS = {"btree", "hash", "gin", "gist", "brin"}
# A DEFAULT, CHECK, generated column or index expression runs its functions with the engine's write login
# on every insert, so only these plain built-ins may be called (nextval, set_config, pg_sleep, dblink...
# may not). The parser writes some SQL-syntax calls as pg_catalog.<name> (trim -> btrim, position, substring).
FUNCTIONS = frozenset({"now", "lower", "upper", "length", "char_length", "octet_length", "btrim", "ltrim", "rtrim",
                       "trim", "coalesce", "nullif", "abs", "round", "greatest", "least", "gen_random_uuid",
                       "position", "substring", "left", "right"})
# An object id cast ('other.seq'::regclass) names an object outside the schema.
OBJECT_ID_TYPES = frozenset({"regclass", "regproc", "regprocedure", "regoper", "regoperator", "regtype", "regconfig",
                             "regdictionary", "regnamespace", "regrole", "regcollation", "oid"})
# Nodes that never belong in the target DDL, by what the error calls them.
FORBIDDEN_NODES = {"SelectStmt": "SELECT", "SubLink": "a subquery", "TableLikeClause": "LIKE",
                   "PartitionBoundSpec": "PARTITION", "PartitionSpec": "PARTITION"}
TARGET_COLUMN = re.compile(r"\bt\.(\w+)")


@dataclass
class DdlInputs:
    note: str                     # what the person asking for the DDL wants it to follow (may be empty)
    task: str                     # the approved task description
    answers: dict[str, str]       # the approver's answers to the contract's open questions
    tables: list[dict]            # contract_tables(config)
    source_schema: dict
    profile: dict
    live_schema: str = "app"
    tagged: set[tuple[str, str]] = field(default_factory=set)


@dataclass
class DdlDraft:
    files: dict[str, str]         # schema_file, indexes_file, constraints_file -> SQL text
    reasons: dict[str, str]       # table -> why
    open_questions: list[str]
    attempts: int
    errors: list[str]             # what the first attempt got wrong, when there was a retry
    usage: dict


def contract_tables(cfg: Config) -> list[dict]:
    """The target tables and columns an approved contract needs, by name: the key, and every target
    column its column checks read (`t.<name>` in a target expression; the expression itself stays out)."""
    out = []
    for t in cfg.tables:
        columns: list[tuple[str, str]] = [(t.target_key_column, "int")]
        for c in t.columns:
            for name in TARGET_COLUMN.findall(c.target) or [c.name]:
                if name not in {n for n, _ in columns}:
                    columns.append((name, str(c.type)))
        out.append({"name": t.name, "source_table": t.source_table, "key": t.target_key_column,
                    "columns": columns, "rows": t.rows})
    return out


def draft_ddl(inputs: DdlInputs, client: ModelClient, endpoint: Endpoint,
              check: Callable[[dict[str, str]], list[str]], max_cost_usd: float = 1.0) -> DdlDraft:
    """Ask the model for the DDL; a draft that fails the static check or the caller's `check` goes back
    once with the errors only."""
    prompt = feedback.render_ddl_prompt(inputs.note, inputs.task, inputs.answers, inputs.tables, inputs.source_schema,
                                        inputs.profile, internal=endpoint.locality == "internal",
                                        tagged=inputs.tagged, target_name=inputs.live_schema)
    messages = [Message(role, text) for role, text in prompt]
    usage = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0, "finish_reasons": []}
    first_errors: list[str] = []
    for attempt in range(1, ATTEMPTS + 1):
        _check_cost(messages, endpoint, usage, max_cost_usd)
        done: Completion = client.complete(messages, None, strict=False, timeout_s=endpoint.timeout_seconds)
        usage["calls"] += 1
        usage["finish_reasons"].append(done.finish_reason)
        usage["input_tokens"] += done.input_tokens
        usage["output_tokens"] += done.output_tokens
        usage["cost_usd"] += endpoint.cost_usd(done.input_tokens, done.cached_tokens, done.output_tokens)
        if done.finish_reason == "length":  # the same prompt would be cut off again
            raise DraftError(f"the answer was cut off at the endpoint's max_output_tokens "
                             f"({endpoint.max_output_tokens}); raise it in the models file",
                             errors=[f"cut off after {done.output_tokens} output tokens"], usage=usage)
        try:
            result = validate(done.text, inputs, check)
        except DraftError as exc:
            if attempt == ATTEMPTS:
                raise DraftError(f"the DDL draft did not pass its checks after {ATTEMPTS} attempts",
                                 errors=exc.errors, usage=usage) from None
            first_errors = exc.errors
            messages = [Message(role, text) for role, text in prompt] + [
                Message("user", feedback.render_draft_retry(exc.errors))]
            try:
                _check_cost(messages, endpoint, usage, max_cost_usd)
            except DraftError as over:
                raise DraftError(str(over), errors=first_errors, usage=usage) from None
            continue
        result.attempts, result.errors, result.usage = attempt, first_errors, usage
        return result
    raise AssertionError("unreachable")


def validate(text: str, inputs: DdlInputs, check: Callable[[dict[str, str]], list[str]]) -> DdlDraft:
    data = _parse(text)
    errors: list[str] = []
    files = {}
    for key, file_key in FILES.items():
        sql = data.get(key, "")
        if not isinstance(sql, str):
            errors.append(f"{key}: must be a string of SQL")
            sql = ""
        files[file_key] = sql.strip() + "\n" if sql.strip() else ""
    if not files["schema_file"]:
        errors.append("schema_sql: missing; give the CREATE TABLE statements")
    reasons = {}
    for i, t in enumerate(data.get("tables") or []):
        if not isinstance(t, dict) or not isinstance(t.get("why"), str) or not t["why"].strip():
            errors.append(f"tables.{i}: needs a name and a \"why\" (one line)")
        else:
            reasons[str(t.get("name"))] = " ".join(t["why"].split())
    wanted = {t["name"] for t in inputs.tables}
    if missing := sorted(wanted - set(reasons)):
        errors.append(f"tables: no \"why\" for {', '.join(missing)}")
    questions = data.get("open_questions") or []
    if not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
        errors.append("open_questions: must be a list of strings")
        questions = []
    for file_key, sql in files.items():
        errors += static_errors(file_key, sql)
    if not errors:
        errors += check(files)
    if errors:
        raise DraftError("the DDL draft did not pass its checks", errors=errors)
    return DdlDraft(files=files, reasons=reasons, open_questions=questions, attempts=1, errors=[], usage={})


def static_errors(file_key: str, sql: str) -> list[str]:
    """What a DDL file may not hold, statement by statement, from its parse tree (amigo/sqltext.py)."""
    name = NAMES[file_key]
    if _dollar_quoted(sql):
        return [f"{name}: dollar quoting is not allowed"]
    try:
        parsed = sqltext.statements(sql)
    except sqltext.SqlTextError as exc:
        return [f"{name}: {exc}"]
    errors = []
    for n, statement in enumerate(parsed, 1):
        if problem := _statement_problem(file_key, statement):
            errors.append(f"{name}, statement {n}: {problem}")
    return errors


def split_statements(sql: str) -> list[str]:
    """The statements of a DDL file as Postgres splits them, each as written (comments kept)."""
    return [s.text for s in sqltext.statements(sql)]


def _statement_problem(file_key: str, statement: sqltext.Statement) -> str | None:
    node = statement.node
    kind = type(node).__name__
    nodes = list(_walk(node))
    kinds = {type(n).__name__ for n in nodes}
    for forbidden, what in FORBIDDEN_NODES.items():  # in order: a subquery reports its SELECT
        if forbidden in kinds:
            return f"{what} is not allowed in the target DDL"
    if kind not in ALLOWED[file_key]:
        return f"{_first_words(statement.text)} ... is not allowed here"
    if kind == "CommentStmt" and (problem := _comment_problem(node)):
        return problem
    if kind == "AlterTableStmt" and any(c.subtype.name not in ALTER_TABLE for c in node.cmds or ()):
        return f"{_first_words(statement.text)} ... is not allowed here: only ADD or VALIDATE CONSTRAINT"
    if kind == "CreateStmt":
        if node.inhRelations:
            return "INHERITS is not allowed in the target DDL"
        if node.tablespacename or node.accessMethod or node.ofTypename:
            return "TABLESPACE, USING and OF are not allowed in the target DDL"
        if node.relation.relpersistence == "t":
            return "a temporary table is not allowed in the target DDL"
    if kind == "IndexStmt" and (node.tableSpace or node.accessMethod not in INDEX_METHODS):
        return f"an index with tablespace or method {node.accessMethod} is not allowed in the target DDL"
    if kind == "CreateEnumStmt" and len(node.typeName) != 1:
        return "a schema-qualified name; use unqualified names"
    for n in nodes:
        if problem := _node_problem(n):
            return problem
    return None


def _node_problem(n) -> str | None:
    kind = type(n).__name__
    if kind == "RangeVar" and (n.schemaname or n.catalogname):
        return "a schema-qualified name; use unqualified names"
    if kind == "TypeName":
        names = [x.sval for x in n.names or ()]
        if len(names) > 1 and names[:-1] != ["pg_catalog"]:
            return "a schema-qualified name; use unqualified names"
        if names and names[-1].lower() in OBJECT_ID_TYPES:
            return f"{names[-1].upper()} is not allowed in the target DDL"
    if kind == "FuncCall":
        names = [x.sval for x in n.funcname]
        if not (names[-1].lower() in FUNCTIONS and (len(names) == 1 or names[:-1] == ["pg_catalog"])):
            return (f"{'.'.join(names)}() is not allowed in the target DDL; only plain built-ins "
                    f"({', '.join(sorted(FUNCTIONS))})")
    if kind == "A_Expr" and n.name and len(n.name) > 1 and [x.sval for x in n.name[:-1]] != ["pg_catalog"]:
        return "a schema-qualified operator is not allowed in the target DDL"
    if kind == "DefElem" and n.defname == "sequence_name":
        return "SEQUENCE NAME is not allowed in the target DDL"
    if kind == "Constraint" and n.indexspace:
        return "TABLESPACE is not allowed in the target DDL"
    return None


def _comment_problem(node) -> str | None:
    kind = node.objtype.name
    if kind not in COMMENT_ON:
        return f"COMMENT ON {kind.removeprefix('OBJECT_')} is not allowed: only on a table, column, type, index or constraint"
    obj = node.object
    names = [x.sval for x in obj.names] if type(obj).__name__ == "TypeName" else (
        [x.sval for x in obj] if isinstance(obj, tuple) else [obj.sval])
    if len(names) != COMMENT_ON[kind]:
        return "a schema-qualified name; use unqualified names"
    return None


def _walk(node):
    """Every node in a parse tree."""
    yield node
    for attr in node:
        value = getattr(node, attr)
        for v in (value if isinstance(value, tuple) else (value,)):
            if isinstance(v, ast.Node):
                yield from _walk(v)


def _dollar_quoted(sql: str) -> bool:
    try:
        return any(t.name == "SCONST" and sql[t.start] == "$" for t in scan(sql))
    except Exception:  # noqa: BLE001 - it doesn't scan: statements() says why
        return False


def _first_words(text: str) -> str:
    code = " ".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    return " ".join(code.split()[:3])
