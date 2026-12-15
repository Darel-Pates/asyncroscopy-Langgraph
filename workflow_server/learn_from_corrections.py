"""Turn a model's corrected tool call into a lesson for the library.

When a tool refuses a call, for example a stage move given in nanometres where metres are expected, and the model then
calls the same tool again in a way that works, the pair is a lesson: the refused inputs with the reason, and the inputs
that worked. The library shows lessons in find_nodes, so the next model sees them before it makes the same mistake.
"""
import json
from typing import Any


def shown(args: Any) -> str:
    """The inputs as compact JSON. Text that is JSON is read first, so '{"a": 1}' and {"a": 1} are the same inputs."""
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except json.JSONDecodeError:
            pass
    return json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)[:300]


class Corrections:
    """Remembers the last call of each tool whose inputs were refused, in one conversation. Only input refusals count:
    a timeout or a busy microscope says nothing about how to call the tool."""

    def __init__(self) -> None:
        self.refused: dict[str, tuple[Any, str]] = {}

    def refused_call(self, tool: str, args: Any, problem: Exception | str) -> None:
        self.refused[tool] = (args, str(problem))

    def worked(self, tool: str, args: Any) -> tuple[str, str] | None:
        """The lesson (problem, fix) when this call corrects a refused one, else None."""
        if tool not in self.refused:
            return None
        bad, problem = self.refused.pop(tool)
        if shown(bad) == shown(args):
            return None
        return f"{tool} refused {shown(bad)}: {problem[:300]}", f"{tool} worked with {shown(args)}"
