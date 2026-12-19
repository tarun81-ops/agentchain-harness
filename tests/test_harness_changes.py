import sqlite3

from harness import changes
from harness.journal import Journal
from harness.ledger import Ledger
from tests.fake_llm import FakeLLM


def ledger():
    led = Ledger()
    led.save({"goal": "g", "constraints": ["c"], "subgoals": ["book at 14:00", "email"]}, instruction="I")
    led.mark_done([1])
    return led, Journal(led.conn)


def test_notice_detection():
    assert changes.find_notice({"x": 1, "notice": "moved"}) == "moved"
    assert changes.find_notice({"x": 1}) is None and changes.find_notice("str") is None


def test_replan_keeps_done_and_records_update():
    led, j = ledger()
    reply = '{"goal": "g at 16:00", "constraints": ["c"], "subgoals": [{"text": "cancel 14:00", "status": "pending"}, {"text": "book at 16:00", "status": "pending"}, {"text": "email", "status": "pending"}]}'
    changes.apply(FakeLLM(lambda m, t: reply), led, j, "moved to 16:00")
    d = led.get()
    assert d["goal"] == "g at 16:00" and d["updates"] == ["moved to 16:00"] and len(d["subgoals"]) == 3


def test_unusable_reply_appends_open_subgoal():
    led, j = ledger()
    changes.apply(FakeLLM(lambda m, t: "??"), led, j, "moved")
    subs = led.get()["subgoals"]
    assert subs[0]["status"] == "done" and "moved" in subs[-1]["text"] and subs[-1]["status"] == "pending"
