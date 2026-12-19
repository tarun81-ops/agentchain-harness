from agents import baseline
from agents.llm import fit_context
from sim.env import Env
from tests.fake_llm import FakeLLM, call, script
from tests.test_sim import TASK

INSTR = {**TASK, "instruction": "Book a room for 8 on 2027-01-12 at 14:00 and email Priya."}


def test_baseline_runs_tools_and_claims_done():
    env = Env(INSTR, 0)
    llm = FakeLLM(script(call("book_room", room_id="R2", date="2027-01-12", slot="14:00"),
                         call("send_email", to="priya@corp.test", subject="Room", body="14:00")))
    out = baseline.run(INSTR, env, llm)
    assert out["claimed_success"] and llm.calls == 3 and len(env.world.bookings) == 1


def test_baseline_stops_at_step_budget():
    env = Env(INSTR, 0)
    llm = FakeLLM(lambda m, t: call("list_bookings"), max_steps=4)
    out = baseline.run(INSTR, env, llm)
    assert out == {**out, "claimed_success": False, "reason": "max_steps"} and llm.calls == 4


def test_fit_context_keeps_system_and_tool_pairs():
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "TASK " * 400},
            call("x"), {"role": "tool", "tool_call_id": "a", "content": "r" * 400},
            call("y"), {"role": "tool", "tool_call_id": "b", "content": "short"}]
    out = fit_context(msgs, 200)
    assert out[0]["content"] == "S"
    assert "truncated" in out[1]["content"]           # task instruction pushed out
    assert out[-2]["tool_calls"] and out[-1]["role"] == "tool"
    assert fit_context(msgs, 10_000) == msgs
