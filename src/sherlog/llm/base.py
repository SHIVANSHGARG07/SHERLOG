"""The model boundary: one method, and it returns a schema — never prose, never a number.

D3 makes the model a replaceable part; that is only true if no call site depends on a vendor.
A node asks for `complete_structured(schema)` and gets a validated object back.

`ScriptedBackend` is the offline implementation. Replay tests and CI use it, so a graph run
needs neither a network nor a key — and a wrong answer type fails loudly instead of silently
being coerced.
"""

from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class ModelBackend(Protocol):
    def complete_structured(self, schema: type[T], prompt: str) -> T: ...


class ScriptedBackend:
    """Returns pre-set answers in order; refuses when the queue runs dry or a type is wrong."""

    def __init__(self, answers: list[BaseModel]) -> None:
        self._answers = list(answers)
        self.prompts: list[str] = []

    def complete_structured(self, schema: type[T], prompt: str) -> T:
        self.prompts.append(prompt)
        if not self._answers:
            raise RuntimeError("ScriptedBackend ran out of answers")
        answer = self._answers.pop(0)
        if not isinstance(answer, schema):
            raise TypeError(
                f"scripted answer is {type(answer).__name__}, expected {schema.__name__}"
            )
        return answer
