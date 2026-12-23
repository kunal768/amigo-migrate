"""The target DDL drafter: for an empty target, a model drafts the CREATE TABLE statements an approved
contract needs; a person approves them on their own.

    tables = contract_tables(config)            # names and types from the approved contract
    result = draft_ddl(DdlInputs(note=..., task=..., tables=tables, ...), client, endpoint, check=...)
    result.files   # {"schema_file": "...", "indexes_file": "...", "constraints_file": "..."}

Like the contract drafter, this does no I/O. `check` is the caller's: it builds the files in a scratch
schema (amigo/engine/ddl.py, rolled back) and returns what is wrong with them. Before that, the files
must pass a static check here: only CREATE TABLE / TYPE / INDEX, ALTER TABLE ... ADD CONSTRAINT and
COMMENT ON a table, column, type, index or constraint; no schema-qualified names, no object id casts, no
dollar quoting, and no function calls but a few plain built-ins. The model never holds a connection.

The prompt holds target table and column names, compared types and keys from the contract, never a
mapping expression; the approved task; the source catalog; and the source profile through
amigo/orchestrator/feedback.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from amigo.checker.config import Config
from amigo.drafter import ATTEMPTS, DraftError, _check_cost, _parse
from amigo.models import Completion, Endpoint, Message, ModelClient
from amigo.orchestrator import feedback

FILES = {"schema_sql": "schema_file", "indexes_sql": "indexes_file", "constraints_sql": "constraints_file"}
NAMES = {"schema_file": "schema.sql", "indexes_file": "indexes.sql", "constraints_file": "constraints.sql"}
# A comment only on what the files create: never on a role, database, schema or anything else.
COMMENT = r"COMMENT\s+ON\s+(TABLE|COLUMN|TYPE|INDEX|CONSTRAINT)\b"
ALLOWED = {  # what each file may hold, statement by statement
    "schema_file": (r"CREATE\s+TYPE\s+\w+\s+AS\s+ENUM\b", r"CREATE\s+TABLE\b", COMMENT),
    "indexes_file": (r"CREATE\s+(UNIQUE\s+)?INDEX\b", COMMENT),
    "constraints_file": (r"ALTER\s+TABLE\s+(ONLY\s+)?\w+\s+ADD\s+CONSTRAINT\b",
                         r"ALTER\s+TABLE\s+(ONLY\s+)?\w+\s+VALIDATE\s+CONSTRAINT\b", COMMENT),
}
FORBIDDEN = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|COPY|EXECUTE|GRANT|REVOKE|DROP|TRUNCATE|FUNCTION|"
                       r"PROCEDURE|TRIGGER|RULE|LANGUAGE|SET|RESET|DO|CALL|INHERITS|TABLESPACE|PARTITION|"
                       # an object id cast ('other.seq'::regclass) names an object outside the schema
                       r"REGCLASS|REGPROC|REGPROCEDURE|REGOPER|REGOPERATOR|REGTYPE|REGCONFIG|REGDICTIONARY|"
                       r"REGNAMESPACE|REGROLE|REGCOLLATION)\b", re.IGNORECASE)
# A word followed by "(" is a type modifier, a keyword's list, a table's columns, or a function call. A
# DEFAULT, CHECK or generated column runs its functions with the engine's write login on every insert,
# so only these plain built-ins may be called (nextval, set_config, pg_sleep, dblink... may not).
FUNCTIONS = frozenset({"now", "lower", "upper", "length", "char_length", "octet_length", "btrim", "ltrim", "rtrim",
                       "trim", "coalesce", "nullif", "abs", "round", "greatest", "least", "gen_random_uuid",
                       "position", "substring", "left", "right"})
CALLABLE = FUNCTIONS | {
    # types with a modifier
    "varchar", "char", "character", "varying", "numeric", "decimal", "timestamp", "timestamptz", "time",
    "timetz", "interval", "bit", "varbit", "float",
    # keywords followed by a list or an expression
    "key", "check", "unique", "enum", "include", "using", "default", "as", "where", "not", "and", "or", "in",
    "with", "btree", "hash", "gin", "gist", "brin", "is", "between", "any", "all", "array",
}
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
# A table or index name followed by its column list: CREATE TABLE t (, REFERENCES t (, ON t (.
NAMED = re.compile(r"\b(TABLE(\s+IF\s+NOT\s+EXISTS)?|REFERENCES|ON)\s+(ONLY\s+)?$", re.IGNORECASE)
# COMMENT ON COLUMN table.column: the one dot that isn't a schema.
COMMENT_COLUMN = re.compile(r"^(\s*COMMENT\s+ON\s+COLUMN\s+\w+)\s*\.\s*(\w+\s+IS\b)", re.IGNORECASE)
# A foreign key's referential actions use DELETE, UPDATE and SET: fine, so they are removed before FORBIDDEN.
REFERENTIAL = re.compile(r"\bON\s+(DELETE|UPDATE)\s+(SET\s+(NULL|DEFAULT)|CASCADE|RESTRICT|NO\s+ACTION)\b",
                         re.IGNORECASE)
QUALIFIED = re.compile(r"\b[A-Za-z_]\w*\s*\.\s*[A-Za-z_\"]")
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
    """What a DDL file may not hold, statement by statement (positions and keywords only)."""
    name = NAMES[file_key]
    try:
        statements = split_statements(sql)
    except ValueError as exc:
        return [f"{name}: {exc}"]
    errors = []
    for n, statement in enumerate(statements, 1):
        code = _code_only(statement)
        if not any(re.match(p, code.strip(), re.IGNORECASE) for p in ALLOWED[file_key]):
            first = " ".join(code.split()[:3])
            errors.append(f"{name}, statement {n}: {first} ... is not allowed here")
        elif m := FORBIDDEN.search(REFERENTIAL.sub(" ", code)):
            errors.append(f"{name}, statement {n}: {m.group(1).upper()} is not allowed in the target DDL")
        elif QUALIFIED.search(COMMENT_COLUMN.sub(r"\1 \2", code)):
            errors.append(f"{name}, statement {n}: a schema-qualified name; use unqualified names")
        elif call := _function_call(code):
            errors.append(f"{name}, statement {n}: {call}() is not allowed in the target DDL; only plain built-ins "
                          f"({', '.join(sorted(FUNCTIONS))})")
    return errors



def _function_call(code: str) -> str | None:
    """The first call of a function that isn't a plain built-in (names of tables and indexes followed by
    their columns don't count)."""
    for m in CALL.finditer(code):
        word = m.group(1)
        if word.lower() not in CALLABLE and not NAMED.search(code[:m.start()]):
            return word
    return None


def split_statements(sql: str) -> list[str]:
    """Split on semicolons outside quotes and comments. Dollar quoting is refused."""
    out, buf, i, n = [], [], 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch == "$" and re.match(r"\$\w*\$", sql[i:]):
            raise ValueError("dollar quoting is not allowed")
        if ch in ("'", '"'):
            end = i + 1
            while True:
                end = sql.find(ch, end)
                if end == -1:
                    raise ValueError("a quote is not closed")
                if sql[end + 1:end + 2] == ch:  # doubled quote: an escaped one
                    end += 2
                    continue
                break
            buf.append(sql[i:end + 1])
            i = end + 1
            continue
        if sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end == -1 else end
            buf.append(sql[i:end])
            i = end
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end == -1:
                raise ValueError("a comment is not closed")
            buf.append(sql[i:end + 2])
            i = end + 2
            continue
        if ch == ";":
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [s for s in out if _code_only(s).strip()]


def _code_only(statement: str) -> str:
    """The statement without comments and with quoted strings and identifiers blanked."""
    s = re.sub(r"--[^\n]*", " ", statement)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.DOTALL)
    s = re.sub(r"'(?:[^']|'')*'", "''", s)
    return re.sub(r'"(?:[^"]|"")*"', "x", s)
