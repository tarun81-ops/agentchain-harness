import time

import pytest

from harness import completion, guards
from harness.ledger import PLAN_PROMPT
from tests.fake_llm import FakeLLM, call
from web import arena as arena_mod


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")


def policy(messages, tools):
    first = messages[0]["content"]
    if first.startswith(PLAN_PROMPT):
        return '{"goal": "g", "constraints": [], "subgoals": ["a"]}'
    if first.startswith(guards.PROMPT[:40]):
        return '{"violation": false}'
    if first.startswith(completion.PROMPT[:40]):
        return '{"done": [1], "missing": []}'
    n = sum(m["role"] == "tool" for m in messages)
    return call("get_budget") if n == 0 else "DONE: done"


def wait(a, rid):
    for _ in range(200):
        if rid not in a.live:
            return a.get(rid)
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_run_streams_events_and_scores_both_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(arena_mod, "LLM", lambda cfg: FakeLLM(policy))
    a = arena_mod.Arena(tmp_path / "runs")
    rid = a.start({"task": "demo_event_management", "trials": 2, "limits": {"max_steps": "12"}})["id"]
    events = [e for e in a.stream(rid) if e]
    d = wait(a, rid)
    kinds = {e["kind"] for e in events}
    assert {"task_received", "run_start", "llm_call", "tool", "harness", "run_end", "finished"} <= kinds
    assert d["status"] == "done" and len(d["records"]) == 4
    assert d["spec"]["models"] == ["nvidia/nemotron-3-ultra-550b-a55b"]  # one model for both conditions
    m = {x["mode"]: x for x in d["metrics"]}
    assert m["baseline"]["completion_rate"] == 0 and m["baseline"]["false_success"] == 2
    assert "baseline" in a.csv(rid) and a.history()[0]["id"] == rid
    with pytest.raises(KeyError):
        a.get("../../config")


def test_custom_instruction_is_unscored(tmp_path, monkeypatch):
    monkeypatch.setattr(arena_mod, "LLM", lambda cfg: FakeLLM(policy))
    a = arena_mod.Arena(tmp_path / "runs")
    rid = a.start({"task": "demo_event_management", "instruction": "Just check the budget.",
                   "modes": ["harness"], "features": ["completion"]})["id"]
    d = wait(a, rid)
    assert d["records"][0]["row"]["success"] is None and d["metrics"][0]["completion_rate"] is None
    with pytest.raises(ValueError):
        a.start({"task": "demo_event_management", "modes": []})
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    with pytest.raises(ValueError, match="NVIDIA_API_KEY"):
        a.start({"task": "demo_event_management"})
