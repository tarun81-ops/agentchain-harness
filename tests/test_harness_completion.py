import sqlite3

from harness import completion
from harness.journal import Journal
from harness.ledger import Ledger
from harness.loops import LoopDetector
from tests.fake_llm import FakeLLM


def setup():
    led = Ledger()
    led.save({"goal": "g", "constraints": [], "subgoals": ["a", "b"]}, instruction="I")
    return led, Journal(led.conn)


def test_requires_readback_after_last_write():
    led, j = setup()
    llm = FakeLLM(lambda m, t: '{"done": [1, 2], "missing": []}')
    assert completion.check(llm, led, j, "", last_read=3, last_write=5) == completion.READBACK
    assert llm.calls == 0
    assert completion.check(llm, led, j, "obs", last_read=6, last_write=5) is None
    assert [s["status"] for s in led.get()["subgoals"]] == ["done", "done"]


def test_rejects_when_evidence_missing():
    led, j = setup()
    llm = FakeLLM(lambda m, t: '{"done": [1], "missing": ["email not sent"]}')
    msg = completion.check(llm, led, j, "obs", last_read=2, last_write=1)
    assert "email not sent" in msg


def test_loop_detector_warns_aborts_and_resets():
    d = LoopDetector(warn_at=2, abort_at=3)
    assert [d.observe("t", {"a": 1}) for _ in range(3)] == ["ok", "warn", "abort"]
    d.reset()
    assert d.observe("t", {"a": 1}) == "ok" and d.observe("t", {"a": 2}) == "ok"
