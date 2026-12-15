"""Save every model turn as one JSON line in the OpenAI chat format, for fine-tuning later.

Each line holds the messages the model was given, the tools it was offered and its reply, so every line is a complete example.
The last line of a conversation holds the whole conversation. Lines of one conversation share its id; label adds a line that
grades it (for example a score), so examples can be kept or dropped by how the work turned out.
"""
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

Message = dict[str, Any]
Call = dict[str, Any]


def openai_messages(messages: list[Message]) -> list[Message]:
    """Our messages in the OpenAI chat format: images become image parts, tool calls carry JSON text arguments."""
    sent = []
    for m in messages:
        one: Message = {"role": m["role"], "content": m["content"]}
        if m.get("images"):
            one["content"] = [{"type": "text", "text": m["content"]},
                              *({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}} for image in m["images"])]
        if m.get("calls"):
            one["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                "name": c["name"], "arguments": c["args"] if isinstance(c["args"], str) else json.dumps(c["args"])}} for c in m["calls"]]
        if m.get("tool"):
            one["tool_call_id"] = m["id"]
        sent.append(one)
    return sent


def conversation_id(messages: list[Message]) -> str:
    """The same system prompt and first request give the same id, so every turn of one conversation shares it."""
    return hashlib.sha256(json.dumps(messages[:2], sort_keys=True, default=str).encode()).hexdigest()[:16]


class TrainingLog:
    """Appends to one JSONL file. Safe to share between threads."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def _append(self, line: dict[str, Any]) -> None:
        with self.lock, self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    def save(self, model: str, messages: list[Message], tools: list[dict[str, Any]], text: str, calls: list[Call]) -> str:
        """Save one turn. Returns the conversation id."""
        conversation = conversation_id(messages)
        reply = openai_messages([{"role": "assistant", "content": text, "calls": calls}])[0]
        self._append({"conversation": conversation, "time": time.time(), "model": model,
                      "messages": [*openai_messages(messages), reply], "tools": tools})
        return conversation

    def label(self, conversation: str, outcome: dict[str, Any]) -> None:
        """Grade a conversation after the fact, for example with the challenge score of the workflow it wrote."""
        self._append({"conversation": conversation, "time": time.time(), "outcome": outcome})
