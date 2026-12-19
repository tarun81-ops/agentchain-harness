"""A FAILED reply is sent back once to untried read-only tools, and list_contacts can find people by role."""
from harness import completion, runner
from harness.ledger import PLAN_PROMPT
from sim.env import Env
from tests.fake_llm import FakeLLM, call
from tests.test_sim import TASK

T = {**TASK, "instruction": "Email the organiser."}


def responder(agent_steps):
    steps = iter(agent_steps)

    def respond(messages, tools):
        if messages[0]["content"].startswith(PLAN_PROMPT):
            return '{"goal": "email", "constraints": [], "subgoals": ["organiser emailed"]}'
        return next(steps, "FAILED: still stuck")
    return respond


def test_failed_is_sent_back_to_untried_read_tools():
    out = runner.run(T, Env(T, 0), FakeLLM(responder(["FAILED: I don't know who the organiser is", call("list_contacts")])))
    users = [m["content"] for m in out["messages"] if m["role"] == "user"]
    assert any(u.startswith("HARNESS: not accepted yet. Before giving up") and "list_contacts" in u for u in users)
    looked_up = [m["content"] for m in out["messages"] if m["role"] == "tool"]
    assert looked_up and "priya@corp.test" in looked_up[0]
    assert out["reason"] == "agent_gave_up"  # still allowed to give up after the lookup nudges


def test_completion_judge_sees_writes_labelled_as_unproven_claims():
    seen = []

    def respond(messages, tools):
        first = messages[0]["content"]
        if first.startswith(PLAN_PROMPT):
            return '{"goal": "email", "constraints": [], "subgoals": ["organiser emailed"]}'
        if first.startswith(completion.PROMPT[:40]):
            seen.append(first)
            return '{"done": [1], "missing": []}'
        return next(steps, "DONE: ok")
    steps = iter([call("send_email", to="priya@corp.test", subject="Hi", body="x"), call("list_sent_emails"), "DONE: sent"])
    runner.run(T, Env(T, 0), FakeLLM(respond), features=["completion"])
    assert seen and "WRITE send_email" in seen[0] and "READ list_sent_emails" in seen[0]
    assert "only if a READ output after that write shows it" in seen[0]


def test_failed_ends_at_once_without_completion_feature():
    llm = FakeLLM(responder(["FAILED: no idea"]))
    out = runner.run(T, Env(T, 0), llm, features=[])
    assert out["reason"] == "agent_gave_up" and llm.calls == 1
