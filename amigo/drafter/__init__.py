"""The contract drafter: a model proposes the whole migration contract, a person reviews it.

    result = draft(DraftInputs(goal=..., source_schema=..., target_schema=..., profile=..., ...),
                   client, endpoint)
    result.config_toml   # the checker config, with a one-line `why` on every item
    result.task          # the task description: the only part the transform model sees

Independent of the transform agent: this package imports nothing from amigo/agent/ and, of the
checker, only amigo/checker/config.py (to validate a draft against the Config model); neither imports
from here. It does no file I/O: the CLI and the API write what it returns. Its prompt is built in
amigo/orchestrator/feedback.py and goes through amigo/models/ like every other model call.

A draft that doesn't validate is sent back once, with the errors only (never the draft or a value from
it), and the model gets one more try.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pydantic
import tomlkit

from amigo.checker.config import Config
from amigo.models import Completion, Endpoint, Message, ModelClient
from amigo.orchestrator import feedback
from amigo.personal import looks_personal

ATTEMPTS = 2
FENCE = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.DOTALL)
CHARS_PER_TOKEN = 2   # schema and profile JSON: a Pagila prompt measured 2.3 characters a token


class DraftError(RuntimeError):
    # kind: "invalid" (the answer failed validation), "too_large" (the prompt doesn't fit the context
    # window), "rate_limit" (over the endpoint's tokens per minute) or "budget" (over the drafting budget).
    def __init__(self, message: str, *, errors: list[str] | None = None, usage: dict | None = None,
                 kind: str = "invalid"):
        super().__init__(message)
        self.errors, self.usage, self.kind = errors or [], usage or {}, kind


@dataclass
class DraftInputs:
    goal: str
    source_schema: dict
    profile: dict
    target_ddl: dict[str, Path]       # schema_file, indexes_file, constraints_file (the caller's)
    target_schema: dict | None = None  # the live target schema, read from the catalog; None if there is none
    live_schema: str = "app"
    source_kind: str = "postgres"
    source_database: str | None = None  # mongodb
    tagged: set[tuple[str, str]] = field(default_factory=set)  # (source table, source column): tags that stay


@dataclass
class Draft:
    config: Config
    config_data: dict           # what the TOML holds, with the `why`s
    task: str
    open_questions: list[str]
    reasons: dict[str, str]     # "tables.payments.columns.amount" -> why
    attempts: int
    errors: list[str]           # what the first attempt got wrong, when there was a retry
    usage: dict                 # input_tokens, output_tokens, cost_usd, calls, finish_reasons
    forced_tags: list[str]      # columns tagged sensitive by Amigo, not the model


def draft(inputs: DraftInputs, client: ModelClient, endpoint: Endpoint, max_cost_usd: float = 2.0) -> Draft:
    internal = endpoint.locality == "internal"
    prompt = feedback.render_draft_prompt(inputs.goal, inputs.source_schema, inputs.target_schema, inputs.profile,
                                          internal, inputs.tagged, inputs.live_schema)
    messages = [Message(role, text) for role, text in prompt]
    usage = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0, "finish_reasons": []}
    first_errors: list[str] = []
    for attempt in range(1, ATTEMPTS + 1):
        _check_cost(messages, endpoint, usage, max_cost_usd)
        done: Completion = client.complete(messages, None, strict=False, timeout_s=endpoint.timeout_seconds)
        usage["calls"] += 1
        usage["finish_reasons"].append(done.finish_reason)  # "length": cut off at max_output_tokens
        usage["input_tokens"] += done.input_tokens
        usage["output_tokens"] += done.output_tokens
        usage["cost_usd"] += endpoint.cost_usd(done.input_tokens, done.cached_tokens, done.output_tokens)
        if done.finish_reason == "length":
            # The same prompt would be cut off again: a retry only costs money.
            raise DraftError(f"the answer was cut off at the endpoint's max_output_tokens "
                             f"({endpoint.max_output_tokens}); raise it in the models file",
                             errors=[f"cut off after {done.output_tokens} output tokens"], usage=usage)
        try:
            result = validate(done.text, inputs)
        except DraftError as exc:
            if attempt == ATTEMPTS:
                raise DraftError(f"the draft did not validate after {ATTEMPTS} attempts", errors=exc.errors,
                                 usage=usage) from None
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


def _check_cost(messages: list[Message], endpoint: Endpoint, usage: dict, max_cost_usd: float) -> None:
    """Before each call: the prompt and the longest answer fit the endpoint's context window (a server such
    as Ollama would otherwise cut the prompt without saying so), and the budget allows the call."""
    prompt_tokens = sum(len(m.content) for m in messages) // CHARS_PER_TOKEN
    if prompt_tokens + endpoint.max_output_tokens > endpoint.context_window:
        raise DraftError(f"the prompt (up to about {prompt_tokens:,} tokens) and the answer ({endpoint.max_output_tokens:,} "
                         f"tokens) don't fit {endpoint.name}'s context window of {endpoint.context_window:,} tokens",
                         usage=usage, kind="too_large")
    tpm = endpoint.tokens_per_minute
    if tpm and prompt_tokens > tpm:
        raise DraftError(f"the prompt (up to about {prompt_tokens:,} tokens) is over {endpoint.name}'s limit of "
                         f"{tpm:,} tokens per minute, so it can never be sent", usage=usage, kind="rate_limit")
    worst = endpoint.cost_usd(prompt_tokens, None, endpoint.max_output_tokens)
    if usage["cost_usd"] + worst > max_cost_usd:
        raise DraftError(f"the next call could cost ${worst:.4f}, over the ${max_cost_usd:.2f} drafting budget "
                         f"(${usage['cost_usd']:.4f} used)", usage=usage, kind="budget")


# ------------------------------------------------------------------ validation

ITEM_KEYS = {"why"}


def validate(text: str, inputs: DraftInputs) -> Draft:
    """Parse a model's answer into a draft, or raise DraftError with every problem found (names and
    positions only: never a value from the answer)."""
    data = _parse(text)
    errors: list[str] = []
    reasons: dict[str, str] = {}
    task = data.pop("task", None)
    questions = data.pop("open_questions", [])
    if not isinstance(task, str) or not task.strip():
        errors.append("task: missing; give the task description as a Markdown string")
    if not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
        errors.append("open_questions: must be a list of strings")
        questions = []

    def why(item: Any, where: str) -> None:
        if not isinstance(item, dict):
            return
        reason = item.pop("why", None)
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"{where}: missing \"why\" (one line)")
        else:
            reasons[where] = " ".join(reason.split())

    tables = data.get("tables")
    if not isinstance(tables, list) or not tables:
        errors.append("tables: missing; propose at least one table")
        tables = []
    for i, t in enumerate(tables):
        where = f"tables.{t.get('name', i) if isinstance(t, dict) else i}"
        why(t, where)
        if isinstance(t, dict):
            for j, c in enumerate(t.get("columns") or []):
                why(c, f"{where}.columns.{c.get('name', j) if isinstance(c, dict) else j}")
            if t.get("quarantine") is not None:
                why(t["quarantine"], f"{where}.quarantine")
    for k, inv in enumerate(data.get("invariants") or []):
        why(inv, f"invariants.{inv.get('name', k) if isinstance(inv, dict) else k}")

    # What the caller decides, not the model.
    data.update({
        "target_schema": f"{inputs.live_schema}_next", "live_schema": inputs.live_schema,
        "quarantine_table": "amigo_meta.rejected_rows",
        "target_ddl": {k: str(v) for k, v in inputs.target_ddl.items()},
        "source": {"kind": inputs.source_kind, **({"database": inputs.source_database} if inputs.source_database else {})},
    })
    forced = _force_tags(tables, inputs, reasons)
    errors += _check_names(tables, inputs)
    config = None
    try:
        config = Config.model_validate(data)
    except pydantic.ValidationError as exc:
        errors += [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
    if errors:
        raise DraftError("the draft did not validate", errors=errors)
    return Draft(config=config, config_data=data, task=task.strip() + "\n", open_questions=questions,
                 reasons=reasons, attempts=1, errors=[], usage={}, forced_tags=forced)


def _parse(text: str) -> dict:
    match = FENCE.search(text)
    body = match.group(1) if match else text.strip()
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise DraftError("not JSON", errors=[f"the answer is not one JSON object ({exc.msg} at line {exc.lineno})"]) from None
    if not isinstance(data, dict):
        raise DraftError("not an object", errors=["the answer must be one JSON object"])
    return data


def _source_columns(t: dict, c: dict, kind: str) -> list[str]:
    source = c.get("source") or ""
    if kind == "mongodb":
        rows = t.get("rows")
        return [source.replace(f"{rows}.", f"{rows}[].", 1) if rows and source.startswith(f"{rows}.") else source]
    return re.findall(r"\bs\.(\w+)", source)


def _force_tags(tables: list, inputs: DraftInputs, reasons: dict) -> list[str]:
    """Columns that read a tagged or personal-looking source column are tagged, whatever the model said:
    a drafted tag is a floor (CLAUDE.md)."""
    forced = []
    for t in tables:
        if not isinstance(t, dict):
            continue
        for c in t.get("columns") or []:
            if not isinstance(c, dict) or c.get("sensitive") or c.get("name") == t.get("key"):
                continue
            cols = _source_columns(t, c, inputs.source_kind)
            reads = [col for col in cols if (t.get("source_table"), col) in inputs.tagged or looks_personal(col)]
            if reads or looks_personal(str(c.get("name", ""))):
                c["sensitive"] = True
                where = f"tables.{t.get('name')}.columns.{c.get('name')}"
                why = (f"it reads {', '.join(reads)}, a tagged or personal-looking source column" if reads
                       else "its name looks personal")
                reasons[where] = (reasons.get(where, "") + f" (tagged sensitive by Amigo: {why})").strip()
                forced.append(where)
    return forced


def _check_names(tables: list, inputs: DraftInputs) -> list[str]:
    """Tables and keys the schemas really have."""
    errors = []
    if inputs.source_kind == "mongodb":
        known = set(inputs.source_schema.get("documents", {}))
        for t in tables:
            if isinstance(t, dict) and t.get("source_table") not in known:
                errors.append(f"tables.{t.get('name')}.source_table: no collection by that name in the source")
        return errors
    schema = inputs.source_schema.get("schema")
    source = inputs.source_schema.get("tables", {})
    target = (inputs.target_schema or {}).get("tables")
    for t in tables:
        if not isinstance(t, dict):
            continue
        where = f"tables.{t.get('name')}"
        st = str(t.get("source_table", ""))
        bare = st.split(".", 1)[1] if st.startswith(f"{schema}.") else None
        if bare not in source:
            errors.append(f"{where}.source_table: no table by that name in the source schema {schema}")
        elif t.get("key", "id") not in {c["name"] for c in source[bare]["columns"]}:
            errors.append(f"{where}.key: the source table has no column by that name")
        if target is not None and t.get("name") not in target:
            errors.append(f"{where}: no table by that name in the target schema")
    return errors


# ------------------------------------------------------------------ output

def config_toml(result: Draft, header: list[str]) -> str:
    """The draft as a checker config file. Every item keeps its `why` (the checker ignores it); the
    goal, the endpoint and the open questions go in comments and `open_questions`. `target_ddl` paths are
    whatever the caller put in DraftInputs (make them relative to where the file is written)."""
    data = json.loads(json.dumps(result.config_data, default=str))
    for t in data.get("tables", []):
        t["why"] = result.reasons.get(f"tables.{t['name']}", "")
        if t.get("quarantine"):
            t["quarantine"]["why"] = result.reasons.get(f"tables.{t['name']}.quarantine", "")
        for c in t.get("columns", []):
            c["why"] = result.reasons.get(f"tables.{t['name']}.columns.{c['name']}", "")
    for inv in data.get("invariants", []):
        inv["why"] = result.reasons.get(f"invariants.{inv['name']}", "")
    return contract_toml(data, header, result.open_questions)


def contract_toml(data: dict, header: list[str], open_questions: list[str] | None = None,
                  answers: dict[str, str] | None = None) -> str:
    """A contract (a checker config whose items carry `why`) as TOML, in a fixed order: top-level fields,
    open questions and their answers, [source], [target_ddl], [[tables]], [[invariants]]."""
    doc = tomlkit.document()
    for line in header:
        doc.add(tomlkit.comment(line))
    for q in open_questions or []:
        doc.add(tomlkit.comment(f"open question: {q}"))
        if answers and answers.get(q):
            doc.add(tomlkit.comment(f"  answer: {answers[q]}"))
    doc.add(tomlkit.nl())
    data = json.loads(json.dumps(data, default=str))
    for key in ("name", "source_timezone", "target_schema", "live_schema", "quarantine_table"):
        if key in data:
            doc[key] = data[key]
    if open_questions is not None:
        doc["open_questions"] = open_questions
    if answers:
        doc["answers"] = answers
    doc["source"] = data.get("source", {})
    doc["target_ddl"] = data["target_ddl"]
    tables = tomlkit.aot()
    for t in data.get("tables", []):
        table = tomlkit.table()
        for k, v in t.items():
            if k not in ("columns", "quarantine") and v is not None:
                table[k] = v
        if t.get("quarantine"):
            table["quarantine"] = {k: v for k, v in t["quarantine"].items() if v is not None}
        cols = tomlkit.aot()
        for c in t.get("columns", []):
            col = tomlkit.table()
            for k, v in c.items():
                if v is not None:
                    col[k] = v
            cols.append(col)
        table["columns"] = cols
        tables.append(table)
    doc["tables"] = tables
    invariants = tomlkit.aot()
    for inv in data.get("invariants", []):
        item = tomlkit.table()
        for k, v in inv.items():
            if v is not None:
                item[k] = v
        invariants.append(item)
    if invariants:
        doc["invariants"] = invariants
    return tomlkit.dumps(doc)
