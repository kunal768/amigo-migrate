"""Tool calls written as text, for endpoints with `tool_call_format = "text_json"`.

Some models (for example `qwen2.5-coder:7b` through Ollama) answer a request that
offers tools with the call written out as JSON in the reply text, instead of an
OpenAI-format `tool_calls` entry:

    {"name": "submit_transform", "arguments": {"table": "orders", "sql": "INSERT ..."}}

This module finds such objects and turns them into ToolCall values. It only
reshapes them: the caller validates each call exactly as it would a native one.
"""

import json
import re
import uuid

from amigo.models.base import ToolCall

_DECODER = json.JSONDecoder()
_EMPTY_WRAPPERS = re.compile(r"```[A-Za-z]*\s*```|<tool_call>\s*</tool_call>")


def parse_text_tool_calls(text: str) -> tuple[list[ToolCall], str]:
    """Return the tool calls written in `text`, and the text that is left once they are removed.

    A tool call is a top-level JSON object with exactly the keys `name` (a string) and
    `arguments` (an object, or a string holding JSON). Other JSON in the text is left alone.
    """
    calls: list[ToolCall] = []
    kept: list[str] = []
    pos = start = 0
    while (pos := text.find("{", pos)) != -1:
        try:
            obj, end = _DECODER.raw_decode(text, pos)
        except ValueError:
            pos += 1
            continue
        if _is_call(obj):
            args = obj["arguments"]
            calls.append(ToolCall(id=f"call_{uuid.uuid4().hex[:8]}", name=obj["name"],
                                  arguments=args if isinstance(args, str) else json.dumps(args)))
            kept.append(text[start:pos])
            start = end
        pos = end
    if not calls:
        return [], text
    kept.append(text[start:])
    rest = _EMPTY_WRAPPERS.sub("", "".join(kept)).strip()
    return calls, rest


def _is_call(obj: object) -> bool:
    return (isinstance(obj, dict) and set(obj) == {"name", "arguments"} and isinstance(obj["name"], str)
            and isinstance(obj["arguments"], (dict, str)))
