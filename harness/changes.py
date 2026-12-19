"""Mid-run goal changes: when a tool result carries a notice, record it verbatim in the ledger
and ask the model to re-plan. Unaffected subgoals keep their status; only affected ones reopen."""
from harness.injection import MARKER
from harness.ledger import STR, STRS, _strs, obj, parse_json

SCHEMA = obj(goal=STR, constraints=STRS, subgoals={"type": "array", "items": obj(
    text=STR, status={"type": "string", "enum": ["done", "pending"]})})

PROMPT = """The task's requirements have changed. Update the plan.
{ledger}
{journal}
New information: {notice}
Reply with only JSON: {{"goal": "...", "constraints": ["..."], "subgoals": [{{"text": "...", "status": "done" or "pending"}}]}}
Keep subgoals that are unaffected and already achieved as "done". Rewrite affected ones and mark them "pending". Add pending subgoals to undo or adjust earlier actions that no longer fit the new requirements."""


def find_notice(result) -> str | None:
    n = result.get("notice") if isinstance(result, dict) else None
    return str(n) if n and n != MARKER else None  # a quarantined notice never re-plans


def apply(llm, ledger, journal, notice: str):
    ledger.add_update(notice)
    prompt = PROMPT.format(ledger=ledger.render(), journal=journal.render(), notice=notice)
    p = parse_json(llm.chat([{"role": "user", "content": prompt}], schema=SCHEMA)["content"]) or {}
    subs = [s for s in (p.get("subgoals") or []) if isinstance(s, (str, dict))]
    if not subs:  # model reply unusable: keep the plan, add the change as an open subgoal
        cur = ledger.get()
        p, subs = {"goal": cur["goal"], "constraints": cur["constraints"]}, cur["subgoals"] + [
            {"text": f"Adapt everything already done to this update: {notice}", "status": "pending"}]
    ledger.save({"goal": str(p.get("goal") or ledger.get()["goal"]),
                 "constraints": _strs(p.get("constraints")) if "constraints" in p else ledger.get()["constraints"],
                 "subgoals": subs})
