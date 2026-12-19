"""Tool registry. `side_effect` is tool metadata (like MCP's readOnlyHint), not task knowledge."""
from sim.tools import booking_portal, budget, calendar, contacts, email, web

OPT_IN = {"web": web}  # tool groups a task must list in its "tools" field; keeps existing tasks' tool sets unchanged

REGISTRY = {}
for _mod in (booking_portal, calendar, email, budget, contacts, web):
    for fn, side_effect, desc, params, required in _mod.TOOLS:
        props = {k: ({"type": t, "description": d, "items": {"type": "string"}} if t == "array"
                     else {"type": t, "description": d}) for k, (t, d) in params.items()}
        REGISTRY[fn.__name__] = {"fn": fn, "side_effect": side_effect,
                                 "group": next((g for g, m in OPT_IN.items() if m is _mod), None), "schema": {
            "type": "function",
            "function": {"name": fn.__name__, "description": desc,
                         "parameters": {"type": "object", "properties": props, "required": required}}}}
