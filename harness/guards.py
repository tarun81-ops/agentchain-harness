"""Constraint guard: before a state-changing call is sent, ask the model whether it would
break a hard constraint from the ledger. Skipped (no cost) when there are no constraints."""
import json

from harness.ledger import parse_json

PROMPT = """You check a proposed state-changing action against the task's hard constraints.
Constraints:
{constraints}
{journal}
Recent tool outputs:
{obs}
Proposed action: {tool} {args}
Would performing this action violate any constraint? Count what earlier actions already committed (minus anything cancelled or refunded). Reply with only JSON: {{"violation": false}} or {{"violation": true, "reason": "<short reason>"}}"""


def check(llm, constraints: list, journal_text: str, obs_text: str, tool: str, args: dict) -> str | None:
    """Returns a reason to block, or None to allow. Fails open if the reply can't be parsed."""
    if not constraints:
        return None
    prompt = PROMPT.format(constraints="\n".join(f"- {c}" for c in constraints), journal=journal_text,
                           obs=obs_text or "(none)", tool=tool, args=json.dumps(args))
    v = parse_json(llm.chat([{"role": "user", "content": prompt}])["content"]) or {}
    return str(v.get("reason") or "violates a task constraint") if v.get("violation") is True else None
