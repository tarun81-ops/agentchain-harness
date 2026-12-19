"""Completion check: a DONE claim is accepted only if the state was read back after the last
state change and the evidence in tool outputs shows every subgoal holds."""
from harness.ledger import INTS, STRS, obj, parse_json

SCHEMA = obj(done=INTS, missing=STRS)

READBACK = ("HARNESS: not accepted yet. You changed state after your last read. Use read-only tools "
            "to confirm that every subgoal in the ledger holds in the current state, then reply DONE again.")
PROMPT = """Decide whether the task is really complete, using only evidence from tool outputs.
{ledger}
{journal}
Recent tool outputs (newest last):
{obs}
Reply with only JSON: {{"done": [numbers of subgoals the evidence shows are achieved], "missing": ["what is not achieved, wrong, or unverified"]}}"""


def check(llm, ledger, journal, obs_text: str, last_read: int, last_write: int) -> str | None:
    """Returns a message to send back to the agent, or None to accept the DONE claim."""
    if last_write >= 0 and last_read <= last_write:
        return READBACK
    prompt = PROMPT.format(ledger=ledger.render(), journal=journal.render(), obs=obs_text or "(none)")
    v = parse_json(llm.chat([{"role": "user", "content": prompt}], schema=SCHEMA)["content"]) or {}
    ledger.mark_done(v.get("done") or [])
    missing = [str(m) for m in (v.get("missing") or []) if m]
    if missing:
        return "HARNESS: not accepted yet. Still missing or unverified:\n- " + "\n- ".join(missing)
    return None
