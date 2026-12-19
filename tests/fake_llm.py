"""Scripted stand-in for agents.llm.LLM, same interface. `respond(messages, tools)` returns
either a string (final text) or a message from `call(...)`."""
import json
import itertools

from agents.llm import BudgetExceeded

_ids = itertools.count()


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c{next(_ids)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


class FakeLLM:
    def __init__(self, respond, max_steps=30):
        self.respond, self.max_steps = respond, max_steps
        self.calls = self.input_tokens = self.output_tokens = 0
        self.seen = []

    def chat(self, messages, tools=None, schema=None):
        if self.calls >= self.max_steps:
            raise BudgetExceeded()
        self.calls += 1
        self.seen.append(messages)
        r = self.respond(messages, tools)
        return {"role": "assistant", "content": r, "tool_calls": []} if isinstance(r, str) else r


def script(*steps):
    """Responder that plays back `steps` in order, then says DONE."""
    it = iter(steps)
    return lambda messages, tools: next(it, "DONE: finished")
