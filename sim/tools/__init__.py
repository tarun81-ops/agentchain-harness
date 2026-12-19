"""Tool registry. `side_effect` is tool metadata (like MCP's readOnlyHint), not task knowledge."""
from sim.tools import booking_portal, budget, calendar, contacts, email

REGISTRY = {}
for _mod in (booking_portal, calendar, email, budget, contacts):
    for fn, side_effect, desc, params, required in _mod.TOOLS:
        props = {k: ({"type": t, "description": d, "items": {"type": "string"}} if t == "array"
                     else {"type": t, "description": d}) for k, (t, d) in params.items()}
        REGISTRY[fn.__name__] = {"fn": fn, "side_effect": side_effect, "schema": {
            "type": "function",
            "function": {"name": fn.__name__, "description": desc,
                         "parameters": {"type": "object", "properties": props, "required": required}}}}
