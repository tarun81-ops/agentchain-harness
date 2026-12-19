"""Wraps an agent policy (the baseline's system prompt + the shared model call) with:
ledger pinning, prompt-injection quarantine, journal/idempotency, verify-after-act, constraint guard, goal-change re-planning,
output compaction, loop detection and an evidence-based completion check.
Task-agnostic: it only knows tool names, which tools change state (tool metadata), and results."""
import json

from opentelemetry import trace

from agents.baseline import SYSTEM, claims_done, parse_call
from agents.llm import BudgetExceeded
from harness import changes, completion, guards, injection, verify
from harness.journal import Journal
from harness.ledger import Ledger, plan
from harness.loops import WARN, LoopDetector

MAX_COMPLETION_REJECTIONS = 2
MAX_NUDGES = 2
LONG_STRING = 1000  # ponytail: fixed cut for long string fields; make it relative to the context cap if tools return long legit text


def _event(name, **attrs):
    """Record a harness decision on the current OpenTelemetry span (the `run` span); no-op without tracing."""
    trace.get_current_span().add_event(f"harness.{name}", {k: str(v)[:300] for k, v in attrs.items()})


def _short(x, n):
    s = json.dumps(x, default=str)
    return s if len(s) <= n else s[:n] + "..."


def compact(x):
    """Shorten very long string fields (log dumps etc.) so they don't flood the context."""
    if isinstance(x, dict):
        return {k: compact(v) for k, v in x.items()}
    if isinstance(x, list):
        return [compact(v) for v in x]
    if isinstance(x, str) and len(x) > LONG_STRING:
        return x[:300] + f"... [{len(x) - 300} chars cut by harness]"
    return x


def run(task: dict, env, llm, cfg=None, db: str = ":memory:") -> dict:
    ledger = Ledger(db)
    journal = Journal(ledger.conn)
    loops = LoopDetector()
    tools, writers = env.tool_schemas(), env.side_effecting
    reads = ", ".join(sorted(t["function"]["name"] for t in tools if t["function"]["name"] not in writers))
    messages = [{"role": "user", "content": task["instruction"]}]
    obs = []
    s = {"t": 0, "last_read": -1, "last_write": -1, "unverified": False, "pending": ""}

    def recent(k=8):
        return "\n".join(f"{n} {_short(a, 200)} -> {_short(r, 900)}" for n, a, r in obs[-k:])

    def call_env(name, args):
        result, removed = injection.quarantine(env.call(name, args))
        if removed:
            _event("injection_quarantined", tool=name)
        return {**result, "harness_security": injection.NOTE} if removed else result

    def execute(name, args):
        if args is None:
            return {"error": "arguments were not valid JSON"}
        s["t"] += 1
        if name not in writers:
            s["last_read"], s["unverified"] = s["t"], False
            return call_env(name, args)
        prev = journal.last(Journal.key(name, args))
        if prev and prev["status"] == "ok":
            _event("journal_skip", tool=name)
            return {"harness": "skipped: this exact action already succeeded earlier, so it was not sent again.",
                    "previous_result": prev["result"]}
        if s["unverified"]:
            _event("verify_block", tool=name)
            return {"harness": verify.BLOCK_NOTE.format(action=s["pending"], reads=reads)}
        # Skip the LLM guard for a first write of this tool whose values all come from the user's own instruction
        # (never from tool output or re-planned goals, which an attacker can influence). Repeats are always guarded:
        # cumulative constraints like a budget depend on what earlier writes already committed.
        if not journal.used(name) and guards.grounded(args, task["instruction"]):
            _event("guard_skip_grounded", tool=name)
            reason = None
        else:
            reason = guards.check(llm, ledger.get()["constraints"], journal.render(), recent(), name, args)
        if reason:
            _event("guard_block", tool=name, reason=reason)
            return {"harness": f"blocked by constraint guard, not executed: {reason}"}
        result = call_env(name, args)
        status = verify.outcome(result)
        journal.record(name, args, status, compact(result))
        s["last_write"] = s["t"]
        loops.reset()
        if status == "uncertain":
            _event("uncertain_outcome", tool=name)
            s["unverified"], s["pending"] = True, f"{name} {json.dumps(args)}"
            result = {**result, "harness": verify.VERIFY_NOTE.format(action=s["pending"], reads=reads)}
        elif status == "failed":
            result = {**result, "harness": verify.FAILED_NOTE.format(reads=reads)}
        return result

    def finish(claimed, reason):
        return {"claimed_success": claimed, "reason": reason, "messages": messages, "ledger": ledger.get()}

    rejections = nudges = 0
    try:
        ledger.save(plan(llm, task["instruction"]), instruction=task["instruction"])
        while True:
            system = SYSTEM + "\n" + injection.RULE + "\n\n" + ledger.render() + "\n" + journal.render()
            msg = llm.chat([{"role": "system", "content": system}] + messages, tools)
            messages.append(msg)
            if not msg["tool_calls"]:
                if claims_done(msg["content"]):
                    why = None if rejections >= MAX_COMPLETION_REJECTIONS else completion.check(
                        llm, ledger, journal, recent(10), s["last_read"], s["last_write"])
                    if why is None:
                        return finish(True, "")
                    rejections += 1
                    _event("completion_rejected", reason=why)
                    messages.append({"role": "user", "content": why})
                    continue
                if msg["content"].strip().upper().startswith("FAILED") or nudges >= MAX_NUDGES:
                    return finish(False, "agent_gave_up")
                nudges += 1
                messages.append({"role": "user", "content": "HARNESS: keep working with the tools, "
                                 "or reply DONE: / FAILED: if you are finished."})
                continue
            for tc in msg["tool_calls"]:
                name, args = parse_call(tc)
                result = compact(execute(name, args))
                obs.append((name, args, result))
                notice = changes.find_notice(result)
                if notice:
                    _event("goal_change", notice=notice)
                    changes.apply(llm, ledger, journal, notice)
                    result = {**result, "harness_ledger": "The plan was updated for this change; see the task ledger."}
                verdict = loops.observe(name, args) if args is not None else "ok"
                if verdict != "ok":
                    _event(f"loop_{verdict}", tool=name)
                if verdict == "warn":
                    result = {**result, "harness_loop": WARN.format(n=loops.counts.most_common(1)[0][1])}
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result)})
                if verdict == "abort":
                    return finish(False, "loop_abort")
    except BudgetExceeded:
        return finish(False, "max_steps")
