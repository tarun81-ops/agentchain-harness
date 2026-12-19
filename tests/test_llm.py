"""The Nemotron client builds the request NVIDIA's API expects; no network."""
from types import SimpleNamespace as NS

import pytest

import config
from agents.llm import NemotronClient
from harness.ledger import PLAN_SCHEMA


class FakeCompletions:
    def __init__(self, message):
        self.message, self.sent = message, []

    def create(self, **kw):
        self.sent.append(kw)
        return NS(usage=NS(prompt_tokens=10, completion_tokens=5), choices=[NS(message=self.message)])


def client(monkeypatch, message):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    monkeypatch.setenv("NEMOTRON_REASONING", "medium")
    c = NemotronClient(config.load())
    c.client = NS(chat=NS(completions=FakeCompletions(message)))
    return c, c.client.chat.completions


def test_tool_call_request_and_reply(monkeypatch):
    tc = NS(id="t1", function=NS(name="get_budget", arguments="{}"))
    c, api = client(monkeypatch, NS(content="", tool_calls=[tc], model_extra={"reasoning_content": "check budget first"}))
    tools = [{"type": "function", "function": {"name": "get_budget", "parameters": {"type": "object", "properties": {}}}}]
    m = c.chat([{"role": "user", "content": "hi"}], tools)
    kw = api.sent[0]
    assert kw["model"] == "nvidia/nemotron-3-ultra-550b-a55b" and kw["tools"] == tools
    assert kw["extra_body"]["chat_template_kwargs"] == {"enable_thinking": True, "medium_effort": True,
                                                        "force_nonempty_content": True}
    assert m["tool_calls"][0]["function"]["name"] == "get_budget" and m["reasoning"] == "check budget first"
    c.chat([{"role": "user", "content": "hi"}, m])  # the reasoning trace is ours, never sent back
    assert "reasoning" not in api.sent[1]["messages"][1] and c.input_tokens == 20


def test_structured_output_sends_json_schema(monkeypatch):
    c, api = client(monkeypatch, NS(content='{"goal": "g", "constraints": [], "subgoals": []}', tool_calls=None, model_extra={}))
    c.chat([{"role": "user", "content": "plan"}], schema=PLAN_SCHEMA)
    rf = api.sent[0]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["schema"] == PLAN_SCHEMA
    assert "tools" not in api.sent[0]


def test_config_rejects_values_nvidia_does_not_accept(monkeypatch):
    monkeypatch.setenv("NEMOTRON_TEMPERATURE", "0")
    with pytest.raises(ValueError):
        config.load()
    monkeypatch.setenv("NEMOTRON_TEMPERATURE", "0.6")
    monkeypatch.setenv("NEMOTRON_REASONING", "max")
    with pytest.raises(ValueError):
        config.load()
