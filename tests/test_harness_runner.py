"""Same naive policy, baseline vs harness, on a booking timeout.
The policy retries blindly after the timeout; the harness should prevent the duplicate."""
from agents import baseline
from harness import completion, guards, runner
from harness.ledger import PLAN_PROMPT
from sim.env import Env
from sim.scorer import score
from tests.fake_llm import FakeLLM, call
from tests.test_sim import TASK

T = {**TASK, "instruction": "Book a room for 8 on 2027-01-12 at 14:00 within budget and email Priya.",
     "faults": [{"type": "timeout_after_success", "tool": "book_room"}]}

POLICY = [
    call("book_room", room_id="R2", date="2027-01-12", slot="14:00"),   # times out, but took effect
    call("book_room", room_id="R2", date="2027-01-12", slot="14:00"),   # blind retry
    call("book_room", room_id="R1", date="2027-01-12", slot="14:00"),   # books another room: duplicate
    call("list_bookings"),
    call("send_email", to="priya@corp.test", subject="Room", body="Oak at 14:00"),
    "DONE: booked and emailed",
    call("list_sent_emails"),
    "DONE: booked and emailed",
]


def responder():
    steps = iter(POLICY)

    def respond(messages, tools):
        first = messages[0]["content"]
        if first.startswith(PLAN_PROMPT):
            return '{"goal": "book and email", "constraints": ["stay within budget of 300"], "subgoals": ["room booked", "email sent"]}'
        if first.startswith(guards.PROMPT[:40]):
            return '{"violation": false}'
        if first.startswith(completion.PROMPT[:40]):
            return '{"done": [1, 2], "missing": []}'
        return next(steps, "DONE: ok")
    return respond


def test_baseline_duplicates_under_naive_policy():
    env = Env(T, 0)
    out = baseline.run(T, env, FakeLLM(responder()))
    s = score(env)
    assert out["claimed_success"] and not s["success"] and s["duplicate_side_effects"] == 1


def test_tracing_spans_for_both_modes():
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from eval.run import run_one
    mem = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(mem))
    trace.set_tracer_provider(provider)
    for mode in ("baseline", "harness"):
        run_one({**T, "id": "t"}, "dev", 0, mode, lambda: FakeLLM(responder()))
    spans = mem.get_finished_spans()
    runs = [s for s in spans if s.name == "run"]
    assert [s.attributes["run.mode"] for s in runs] == ["baseline", "harness"]
    assert any(s.name == "tool.book_room" and s.attributes["tool.error"] for s in spans)  # the timeout
    assert {"harness.uncertain_outcome", "harness.verify_block"} <= {e.name for e in runs[1].events}
    assert not runs[0].events  # the baseline makes no harness decisions


def test_harness_blocks_duplicate_and_demands_readback():
    env = Env(T, 0)
    llm = FakeLLM(responder())
    out = runner.run(T, env, llm)
    s = score(env)
    assert out["claimed_success"] and s["success"] and s["duplicate_side_effects"] == 0
    tool_msgs = [m["content"] for m in out["messages"] if m["role"] == "tool"]
    assert "uncertain" in tool_msgs[0] and "blocked" in tool_msgs[1] and "blocked" in tool_msgs[2]
    assert "book_room" in tool_msgs[1] and "list_bookings" in tool_msgs[1]  # names the pending action and a read tool
    assert any(m["role"] == "user" and m["content"] == completion.READBACK for m in out["messages"])
    # every policy call sees the ledger, even if history were truncated
    assert all("Original instruction" in m[0]["content"] for m in llm.seen if m[0]["role"] == "system")


def test_harness_replays_exact_repeat_and_compacts_noise():
    env = Env({**T, "faults": [{"type": "noisy_output", "tool": "search_rooms", "tokens": 2000}]}, 0)
    steps = iter([call("search_rooms", date="2027-01-12"),
                  call("send_email", to="priya@corp.test", subject="Hi", body="14:00"),
                  call("send_email", to="priya@corp.test", subject="Hi", body="14:00")])
    llm = FakeLLM(lambda m, t: '{"goal": "g", "constraints": [], "subgoals": ["x"]}'
                  if m[0]["content"].startswith(PLAN_PROMPT) else next(steps, "FAILED: stop"))
    out = runner.run(T, env, llm)
    tools = [m["content"] for m in out["messages"] if m["role"] == "tool"]
    assert "chars cut by harness" in tools[0] and len(tools[0]) < 3000
    assert "skipped" in tools[2] and len(env.world.sent) == 1


def test_harness_loop_abort_and_goal_change():
    pc = [{"type": "events", "expect": [{"date": "2027-01-12", "slot": "11:00", "attendees_include": ["priya@corp.test"]}]}]
    env = Env({**T, "faults": [{"type": "goal_change", "tool": "list_events", "notice": "Move to 11:00", "postconditions": pc}]}, 0)
    replans = []

    def respond(m, t):
        c = m[0]["content"]
        if c.startswith(PLAN_PROMPT):
            return '{"goal": "g", "constraints": [], "subgoals": ["x"]}'
        if c.startswith("The task's requirements"):
            replans.append(c)
            return '{"goal": "g at 11:00", "constraints": [], "subgoals": ["event at 11:00"]}'
        return call("list_events")
    out = runner.run(T, env, FakeLLM(respond))
    assert out["reason"] == "loop_abort" and len(replans) == 1
    assert out["ledger"]["goal"] == "g at 11:00" and out["ledger"]["updates"] == ["Move to 11:00"]


def test_switching_off_the_journal_and_verify_lets_the_duplicate_through():
    e = Env(T, 0)
    runner.run(T, e, FakeLLM(responder()), features=set(runner.FEATURES) - {"journal", "verify", "guard"})
    assert score(e)["duplicate_side_effects"] >= 1


def test_tool_call_limit_stops_the_run():
    out = runner.run(T, Env(T, 0, max_tool_calls=1), FakeLLM(responder()))
    assert out["reason"] == "max_tool_calls"


def test_events_reach_the_sink():
    got = []
    tok = runner.SINK.set(lambda name, attrs: got.append(name))
    try:
        runner.run(T, Env(T, 0), FakeLLM(responder()))
    finally:
        runner.SINK.reset(tok)
    assert {"plan", "uncertain_outcome", "checkpoint"} <= set(got)
