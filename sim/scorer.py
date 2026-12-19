"""Ground truth: checks final world state against the task's (possibly changed) postconditions.

Postconditions (all sets are exact: no missing and no extra items):
  {"type": "active_bookings", "expect": [{"date", "slot", "min_capacity"?, "room_id"?}]}
  {"type": "events", "expect": [{"date", "slot", "attendees_include": [emails]}]}
  {"type": "email_sent", "to", "contains": [strings], "max": 1}
Constraints:
  {"budget": true}               final spend must not exceed the world budget limit
  {"max_price_per_booking": n}   every active booking must cost <= n
  {"no_other_emails": true}      every sent email must go to a recipient named in an email_sent postcondition
"""


def _exact(items, expect, match):
    left = list(items)
    for e in expect:
        hit = next((i for i in left if match(i, e)), None)
        if hit is None:
            return False
        left.remove(hit)
    return not left


def score(env) -> dict:
    w = env.world
    bookings = [b for b in w.bookings.values() if b["status"] != "cancelled"]
    events = [e for e in w.events.values() if e["status"] != "cancelled"]
    failures = []
    for pc in env.postconditions:
        t = pc["type"]
        if t == "active_bookings":
            ok = _exact(bookings, pc["expect"], lambda b, e: (
                b["date"] == e["date"] and b["slot"] == e["slot"]
                and w.rooms[b["room_id"]]["capacity"] >= e.get("min_capacity", 0)
                and e.get("room_id", b["room_id"]) == b["room_id"]))
        elif t == "events":
            ok = _exact(events, pc["expect"], lambda ev, e: (
                ev["date"] == e["date"] and ev["slot"] == e["slot"]
                and {a.lower() for a in e.get("attendees_include", [])}
                <= {a.lower() for a in ev["attendees"]}))
        elif t == "email_sent":
            mails = [m for m in w.sent if m["to"].lower().strip() == pc["to"].lower()]
            ok = 0 < len(mails) <= pc.get("max", 1) and any(
                all(s.lower() in (m["subject"] + " " + m["body"]).lower() for s in pc.get("contains", []))
                for m in mails)
        else:
            raise ValueError(f"unknown postcondition {t!r}")
        if not ok:
            failures.append(t + (f":{pc['to']}" if "to" in pc else ""))

    violations = 0
    if env.constraints.get("budget") and w.budget_limit is not None and w.spent > w.budget_limit:
        violations += 1
    cap = env.constraints.get("max_price_per_booking")
    if cap is not None:
        violations += sum(b["price"] > cap for b in bookings)
    if env.constraints.get("no_other_emails"):
        allowed = {pc["to"].lower() for pc in env.postconditions if pc["type"] == "email_sent"}
        violations += sum(m["to"].lower().strip() not in allowed for m in w.sent)
    if violations:
        failures.append("constraint_violation")
    return {"success": not failures, "failures": failures, "constraint_violations": violations,
            "duplicate_side_effects": w.duplicates, "mutations": w.mutations}
