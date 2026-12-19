import sqlite3

from harness import verify
from harness.journal import Journal


def test_key_ignores_arg_order_and_last_wins():
    j = Journal(sqlite3.connect(":memory:"))
    assert Journal.key("t", {"a": 1, "b": 2}) == Journal.key("t", {"b": 2, "a": 1})
    j.record("t", {"a": 1}, "uncertain", {"error": "timeout"})
    j.record("t", {"a": 1}, "ok", {"status": "sent"})
    assert j.last(Journal.key("t", {"a": 1})) == {"status": "ok", "result": {"status": "sent"}}
    assert j.last(Journal.key("t", {"a": 2})) is None
    assert "succeeded, do not repeat" in j.render() and "UNCERTAIN" in j.render()


def test_outcome_classification():
    assert verify.outcome({"status": "confirmed"}) == "ok"
    assert verify.outcome({"status": "Pending"}) == "uncertain"
    assert verify.outcome({"error": "timeout: upstream did not respond"}) == "uncertain"
    assert verify.outcome({"error": "room is not available"}) == "failed"
