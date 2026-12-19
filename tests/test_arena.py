import time

import pytest
from cryptography.fernet import Fernet

from harness import completion, guards
from harness.ledger import PLAN_PROMPT
from tests.fake_llm import FakeLLM, call
from web import arena as arena_mod
from web import models

KEY = "sk-test-SECRET-1234567890"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setattr(models, "probe", lambda *a: "ok")
    return models.Store(tmp_path / "a.db")


def test_key_is_validated_encrypted_and_never_listed(store, tmp_path, monkeypatch):
    m = store.add({"provider": "groq", "api_key": KEY, "model": "m1", "price_in": "0.1", "price_out": "0.4"})
    assert m["key_hint"] == "7890" and m["base_url"] == models.PROVIDERS["groq"]
    assert KEY not in str(store.list())
    assert KEY.encode() not in (tmp_path / "a.db").read_bytes()
    cfg = store.config(m["id"], {"max_steps": "7", "bogus": 1})
    assert cfg.api_key == KEY and cfg.model == "m1" and cfg.max_steps == 7
    monkeypatch.setattr(models, "probe", lambda *a: "AuthenticationError: bad key")
    with pytest.raises(ValueError, match="bad key"):
        store.add({"provider": "openai", "api_key": "x", "model": "m"})
    with pytest.raises(ValueError):
        store.add({"provider": "nope", "api_key": "x", "model": "m"})
    assert len(store.list()) == 1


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


def test_run_streams_events_and_scores_both_modes(store, tmp_path, monkeypatch):
    mid = store.add({"provider": "groq", "api_key": KEY, "model": "m1"})["id"]
    monkeypatch.setattr(arena_mod, "LLM", lambda cfg: FakeLLM(policy))
    a = arena_mod.Arena(store, tmp_path / "runs")
    rid = a.start({"task": "demo_event_management", "models": [mid], "trials": 2})["id"]
    events = [e for e in a.stream(rid) if e]
    d = wait(a, rid)
    kinds = {e["kind"] for e in events}
    assert {"task_received", "run_start", "llm_call", "tool", "harness", "run_end", "finished"} <= kinds
    assert d["status"] == "done" and len(d["records"]) == 4
    m = {x["mode"]: x for x in d["metrics"]}
    assert m["baseline"]["completion_rate"] == 0 and m["baseline"]["false_success"] == 2
    assert "baseline" in a.csv(rid) and a.history()[0]["id"] == rid
    with pytest.raises(KeyError):
        a.get("../../config")


def test_custom_instruction_is_unscored(store, tmp_path, monkeypatch):
    mid = store.add({"provider": "groq", "api_key": KEY, "model": "m1"})["id"]
    monkeypatch.setattr(arena_mod, "LLM", lambda cfg: FakeLLM(policy))
    a = arena_mod.Arena(store, tmp_path / "runs")
    rid = a.start({"task": "demo_event_management", "instruction": "Just check the budget.", "models": [mid],
                   "modes": ["harness"], "features": ["completion"]})["id"]
    d = wait(a, rid)
    assert d["records"][0]["row"]["success"] is None and d["metrics"][0]["completion_rate"] is None
    with pytest.raises(ValueError):
        a.start({"task": "demo_event_management", "models": []})
