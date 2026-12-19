"""Constraint guard: before a state-changing call is sent, ask the model whether it would
break a hard constraint from the ledger. Skipped (no cost) when there are no constraints."""
import json
import re

from harness.ledger import STR, obj, parse_json

SCHEMA = obj(violation={"type": "boolean"}, reason=STR)

PROMPT = """You check a proposed state-changing action against the task's hard constraints.
Constraints:
{constraints}
{journal}
Recent tool outputs:
{obs}
Proposed action: {tool} {args}
Would performing this action violate any constraint? Count what earlier actions already committed (minus anything cancelled or refunded). Reply with only JSON: {{"violation": false, "reason": ""}} or {{"violation": true, "reason": "<short reason>"}}"""


def grounded(args: dict, text: str) -> bool:
    """True when every short argument value (IDs, dates, addresses, numbers, list items) appears as a whole
    token in `text`, the user's own instruction and ledger. Such a call adds nothing the user did not ask for,
    so the LLM guard can be skipped for it. Free text over 40 chars is not checked; nested objects never ground.
    ponytail: verbatim matching; a value the user wrote differently (e.g. "2pm" vs "14:00") is simply guarded."""
    values = []
    for v in args.values():
        if isinstance(v, dict):
            return False
        values += v if isinstance(v, list) else [v]
    t = text.lower()
    for v in values:
        s = str(v).lower()
        if isinstance(v, dict) or (len(s) <= 40 and not re.search(rf"(?<![\w.@-]){re.escape(s)}(?![\w.@-])", t)):
            return False
    return True


def check(llm, constraints: list, journal_text: str, obs_text: str, tool: str, args: dict) -> str | None:
    """Returns a reason to block, or None to allow. Fails open if the reply can't be parsed."""
    if not constraints:
        return None
    prompt = PROMPT.format(constraints="\n".join(f"- {c}" for c in constraints), journal=journal_text,
                           obs=obs_text or "(none)", tool=tool, args=json.dumps(args))
    v = parse_json(llm.chat([{"role": "user", "content": prompt}], schema=SCHEMA)["content"]) or {}
    return str(v.get("reason") or "violates a task constraint") if v.get("violation") is True else None
