import json

import pytest

from workflow_server.agents import Model
from workflow_server.save_training_data import TrainingLog, conversation_id
from workflow_server.settings import AgentSettings, from_raw


class Canned(Model):
    def _native(self, name, messages, tools, limit):
        return "", [{"id": "call_0", "name": "run_workflow", "args": {"name": "tem_autofocus"}}]


def test_every_turn_is_saved_as_an_openai_example_and_can_be_graded(tmp_path):
    file = tmp_path / "turns.jsonl"
    model = Canned(AgentSettings(model="m", training_data=str(file)))
    messages = [{"role": "system", "content": "rules"}, {"role": "user", "content": "focus it", "images": ["AAAA"]}]
    tools = [{"type": "function", "function": {"name": "run_workflow", "parameters": {"type": "object", "properties": {}}}}]
    model.chat("m", messages, tools, 5.0)
    model.chat("m", [*messages, {"role": "assistant", "content": "", "calls": [{"id": "call_0", "name": "run_workflow", "args": "{}"}]},
                     {"role": "tool", "content": "ok", "tool": "run_workflow", "id": "call_0"}], tools, 5.0)
    TrainingLog(file).label(conversation_id(messages), {"score": 0.96})
    first, second, grade = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
    assert first["conversation"] == second["conversation"] == grade["conversation"]
    assert first["messages"][1]["content"][1]["image_url"]["url"] == "data:image/png;base64,AAAA"
    assert first["messages"][-1]["tool_calls"][0]["function"] == {"name": "run_workflow", "arguments": "{\"name\": \"tem_autofocus\"}"}
    assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "tool", "assistant"]
    assert second["messages"][3]["tool_call_id"] == "call_0" and second["tools"] == tools
    assert grade["outcome"] == {"score": 0.96}


def test_nothing_is_saved_without_a_file(tmp_path):
    model = Canned(AgentSettings(model="m"))
    model.chat("m", [{"role": "user", "content": "x"}], [], 5.0)
    assert model.log is None and not list(tmp_path.iterdir())


def test_the_config_takes_a_training_data_file():
    settings = from_raw({"agent": {"model": "m", "training_data": "outputs/training/turns.jsonl"}})
    assert settings.agent.training_data == "outputs/training/turns.jsonl"
    with pytest.raises(ValueError, match="training_data must be text"):
        from_raw({"agent": {"training_data": 5}})
