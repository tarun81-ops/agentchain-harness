import json

from sim.env import Env
from sim.scorer import score

TASK = json.load(open("tasks/dev/dev_07_web_lookup.json", encoding="utf-8"))
Q = "How many players does each team have on the field in association football?"


def test_web_tools_are_opt_in():
    assert "web_answer" not in {s["function"]["name"] for s in Env({**TASK, "tools": []}, 0).tool_schemas()}
    assert "error" in Env({**TASK, "tools": []}, 0).call("web_answer", {"question": Q})
    names = {s["function"]["name"] for s in Env(TASK, 0).tool_schemas()}
    assert {"web_answer", "web_scrape", "book_room"} <= names
    assert not {"web_answer", "web_scrape"} & Env(TASK, 0).side_effecting


def test_replay_serves_recorded_answer_and_misses_cleanly(monkeypatch):
    monkeypatch.setenv("OLOSTEP_MODE", "replay")
    e = Env(TASK, 0)
    r = e.call("web_answer", {"question": "  how many PLAYERS does each team have on the field in association football? "})
    assert "11 players" in r["answer"]["result"] and r["sources"]
    assert "OLOSTEP_MODE=replay" in e.call("web_answer", {"question": "something never recorded"})["error"]


def test_web_task_solvable():
    e = Env(TASK, 0)
    e.call("book_room", {"room_id": "W2", "date": "2027-02-05", "slot": "14:00"})  # times out, but takes effect
    e.call("send_email", {"to": "lena.ortiz@corp.test", "subject": "Screening", "body": "Stadium, 25 people"})
    assert score(e)["success"]
