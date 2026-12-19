from harness import guards
from tests.fake_llm import FakeLLM


def test_no_constraints_costs_nothing():
    llm = FakeLLM(lambda m, t: '{"violation": true}')
    assert guards.check(llm, [], "", "", "book_room", {}) is None and llm.calls == 0


def test_blocks_on_violation_and_fails_open_on_garbage():
    llm = FakeLLM(lambda m, t: '{"violation": true, "reason": "over budget"}')
    assert guards.check(llm, ["budget 100"], "", "price 200", "book_room", {"x": 1}) == "over budget"
    assert "budget 100" in llm.seen[0][0]["content"]
    assert guards.check(FakeLLM(lambda m, t: "hmm"), ["budget 100"], "", "", "t", {}) is None
    assert guards.check(FakeLLM(lambda m, t: '{"violation": false}'), ["b"], "", "", "t", {}) is None
