from harness.ledger import Ledger, parse_json, plan
from tests.fake_llm import FakeLLM


def test_plan_parses_json_and_falls_back():
    good = FakeLLM(lambda m, t: 'Sure: {"goal": "g", "constraints": ["budget 5"], "subgoals": ["a", "b"]}')
    assert plan(good, "do x") == {"goal": "g", "constraints": ["budget 5"], "subgoals": ["a", "b"]}
    bad = FakeLLM(lambda m, t: "no json here")
    assert plan(bad, "do x") == {"goal": "do x", "constraints": [], "subgoals": ["do x"]}
    assert parse_json("{broken") is None


def test_ledger_roundtrip_render_and_persistence(tmp_path):
    db = str(tmp_path / "l.sqlite")
    led = Ledger(db)
    led.save({"goal": "g", "constraints": ["c1"], "subgoals": ["s1", "s2"]}, instruction="INSTR")
    led.mark_done([2, 99])
    led.add_update("moved to 16:00")
    again = Ledger(db).get()  # survives a restart
    assert again["subgoals"] == [{"text": "s1", "status": "pending"}, {"text": "s2", "status": "done"}]
    text = Ledger(db).render()
    assert "INSTR" in text and "2. [done] s2" in text and "moved to 16:00" in text
    led.save({"goal": "g2", "constraints": [], "subgoals": [{"text": "s3", "status": "done"}]})
    assert led.get()["instruction"] == "INSTR" and led.get()["subgoals"] == [{"text": "s3", "status": "done"}]
