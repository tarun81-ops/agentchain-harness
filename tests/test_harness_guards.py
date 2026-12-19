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


def test_grounded_only_when_every_short_value_is_in_the_instruction():
    ins = "Email priya.nair@corp.test and book R2 on 2027-01-12 at 14:00 for 8 people."
    assert guards.grounded({"to": "priya.nair@corp.test", "subject": "2027-01-12"}, ins)
    assert guards.grounded({"room_id": "R2", "attendees": ["priya.nair@corp.test"], "body": "x" * 50}, ins)
    assert not guards.grounded({"to": "x@evil.test"}, ins)                       # an injected recipient
    assert not guards.grounded({"to": "nair@corp.test"}, ins)                    # a substring is not a token
    assert not guards.grounded({"seats": 1}, ins)                                # "1" only appears inside dates
    assert not guards.grounded({"filter": {"to": "priya.nair@corp.test"}}, ins)  # nested objects never ground
