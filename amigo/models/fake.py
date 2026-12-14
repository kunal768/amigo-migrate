"""A scripted model client for tests. Records every request it receives."""

import copy
from collections.abc import Callable
from dataclasses import dataclass

from amigo.models.base import Completion, Message, ToolSpec

Step = Completion | Exception | Callable[[list[Message]], Completion]


@dataclass
class Request:
    messages: list[Message]
    tools: list[ToolSpec] | None
    strict: bool


class FakeModelClient:
    def __init__(self, script: list[Step]):
        self.script = list(script)
        self.requests: list[Request] = []

    def complete(self, messages, tools, *, strict, timeout_s) -> Completion:
        self.requests.append(Request(copy.deepcopy(messages), copy.deepcopy(tools), strict))
        if not self.script:
            raise AssertionError("FakeModelClient: script exhausted (an unexpected extra call)")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step(messages) if callable(step) else step
