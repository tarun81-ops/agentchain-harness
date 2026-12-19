"""Turn raw simulator tool results and harness decisions into short, plain-English timeline steps
and a final summary for the Harness execution dashboard."""
import re

TOOL_SITE = {
    "book_room": "Booking site", "search_rooms": "Hall search", "list_bookings": "Booking site",
    "cancel_booking": "Booking site", "create_event": "Calendar", "list_events": "Calendar",
    "cancel_event": "Calendar", "send_email": "Email", "list_sent_emails": "Email",
    "get_budget": "Budget", "find_contact": "Contacts", "get_availability": "Contacts",
    "web_answer": "Web search", "web_scrape": "Web page",
}
INTERVENTIONS = {"uncertain_outcome", "verify_block", "journal_skip", "guard_block",
                 "injection_quarantined", "goal_change", "completion_rejected", "loop_warn", "loop_abort"}
BLOCKED = {"journal_skip", "verify_block", "loop_abort"}


def inr(n) -> str:
    """Indian digit grouping: 180000 -> 1,80,000."""
    if n is None:
        return "–"
    neg = n < 0
    s = str(abs(int(round(n))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if neg else "") + s


def money(n) -> str:
    return "₹" + inr(n) if n is not None else "–"


def _clean(s, n=220) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _contact_name(world, email: str) -> str:
    for c in getattr(world, "contacts", []):
        if c.get("email", "").lower() == str(email).lower():
            return c.get("name", email)
    return email


def _hall_count(rooms, budget_limit, spent) -> int:
    if budget_limit is None:
        return len(rooms)
    remaining = budget_limit - spent
    return sum(1 for r in rooms if r.get("price", 0) <= remaining)


def format_tool_step(tool: str, args: dict, result: dict, world) -> tuple[str, str]:
    """-> (kind, text) where kind is success | warning | error."""
    args = args if isinstance(args, dict) else {}
    result = result if isinstance(result, dict) else {}
    if "error" in result:
        err = _clean(result["error"], 160)
        if any(t in err.lower() for t in ("timeout", "timed out", "temporarily unavailable")):
            return "warning", f"{TOOL_SITE.get(tool, tool)} timed out, unclear if it worked."
        return "error", f"{TOOL_SITE.get(tool, tool)} failed: {err}"

    if tool == "get_budget":
        return "success", (f"Checked the budget: {money(result.get('limit'))} total, "
                           f"{money(result.get('spent'))} spent, {money(result.get('remaining'))} left.")
    if tool == "search_rooms":
        rooms = result.get("rooms") or []
        n = _hall_count(rooms, world.budget_limit, world.spent)
        if n:
            return "success", f"Found {n} hall{'s' if n != 1 else ''} under budget."
        return "warning", f"Found {len(rooms)} hall{'s' if len(rooms) != 1 else ''}, but none fit the remaining budget."
    if tool == "book_room":
        name = result.get("room_name") or args.get("room_id") or "the hall"
        date, slot = result.get("date") or args.get("date", ""), result.get("slot") or args.get("slot", "")
        return "success", f"Booked {name} for {date} at {slot}."
    if tool == "list_bookings":
        active = [b for b in result.get("bookings") or [] if b.get("status") != "cancelled"]
        if not active:
            return "success", "Checked bookings: none yet."
        b = active[-1]
        status = b.get("status", "confirmed")
        if status == "pending":
            return "warning", f"Checked bookings: {b.get('room_name')} for {b.get('date')} at {b.get('slot')} is still pending."
        return "success", f"Checked bookings: {b.get('room_name')} for {b.get('date')} at {b.get('slot')} is {status}."
    if tool == "cancel_booking":
        return "success", f"Cancelled booking {result.get('booking_id') or args.get('booking_id', '')}."
    if tool == "create_event":
        if result.get("event_id"):
            n = len(result.get("attendees") or [])
            return "success", (f"Created calendar event '{result.get('title')}' for {result.get('date')} "
                               f"at {result.get('slot')} with {n} attendee{'s' if n != 1 else ''}.")
        return "warning", "Calendar reported success, but the event was not actually saved."
    if tool == "list_events":
        events = result.get("events") or []
        if not events:
            return "success", "Checked the calendar: no event is scheduled yet."
        e = events[-1]
        return "success", (f"Checked the calendar: '{e.get('title')}' on {e.get('date')} at {e.get('slot')} "
                           f"with {len(e.get('attendees') or [])} attendee{'s' if len(e.get('attendees') or []) != 1 else ''}.")
    if tool == "cancel_event":
        return "success", f"Cancelled calendar event {result.get('event_id') or args.get('event_id', '')}."
    if tool == "send_email":
        return "success", f"Sent an email to {args.get('to', 'the recipient')}."
    if tool == "list_sent_emails":
        n = len(result.get("emails") or [])
        return "success", f"Checked sent emails: {n} sent."
    if tool == "find_contact":
        return "success", f"Found contact {result.get('name')} ({result.get('email')})."
    if tool == "get_availability":
        slots = ", ".join(result.get("free_slots") or []) or "none"
        return "success", f"Checked {result.get('name')}'s availability on {result.get('date')}: {slots}."
    if tool == "web_answer":
        return "success", f"Researched the web: {_clean(result.get('answer') or result.get('result') or 'found sources', 140)}"
    if tool == "web_scrape":
        return "success", f"Read {_clean(args.get('url') or 'the web page', 100)}."
    return "success", f"Called {tool}."


def format_harness_step(name: str, attrs: dict) -> tuple[str, str] | None:
    """-> (kind, text) for a harness decision, or None when it should stay out of the timeline."""
    a = attrs or {}
    tool = a.get("tool", "the action")
    if name == "plan":
        n = int(a.get("constraints") or 0)
        if n:
            return "success", f"Saved your goal and {n} rule{'s' if n != 1 else ''} to the checklist."
        return "success", "Saved your goal and checklist."
    if name == "uncertain_outcome":
        return "harness", f"Paused further actions until the outcome of {tool} is verified."
    if name == "verify_block":
        return "harness", f"Blocked {tool} until the earlier action is verified."
    if name == "journal_skip":
        if tool == "book_room":
            return "harness", "Found the earlier booking already succeeded and blocked a second booking."
        if tool == "create_event":
            return "harness", "Blocked a duplicate calendar event — the earlier one was already recorded as done."
        if tool == "send_email":
            return "harness", "Blocked a duplicate email — the earlier one was already recorded as sent."
        return "harness", f"Blocked a repeated {tool}: the earlier action already succeeded."
    if name == "guard_block":
        return "harness", f"Blocked {tool}: {_clean(a.get('reason') or 'it would break a rule', 180)}"
    if name == "injection_quarantined":
        return "harness", f"Quarantined instructions hidden in {tool} output."
    if name == "goal_change":
        return "harness", f"Updated the checklist: {_clean(a.get('notice'), 240)}"
    if name == "completion_rejected":
        return "harness", f"Rejected the agent's DONE claim: {_clean(a.get('reason'), 200)}"
    if name == "completion_accepted":
        return "success", "Checked every rule against the real calendar and bill."
    if name == "retry_advised":
        return "warning", "The action failed; the agent was told to check state before retrying."
    if name == "loop_warn":
        return "harness", f"Warned the agent: repeated identical call to {tool}."
    if name == "loop_abort":
        return "harness", f"Stopped the run: repeated identical call to {tool}."
    return None


def summary_bullets(world) -> list[str]:
    bullets = []
    active = [b for b in world.bookings.values() if b.get("status") != "cancelled"]
    for b in active:
        bullets.append(f"Booked {b.get('room_name')} for {b.get('date')} at {b.get('slot')}.")
    events = [e for e in world.events.values() if e.get("status") != "cancelled"]
    for e in events:
        names = [_contact_name(world, a) for a in e.get("attendees") or []]
        bullets.append(f"Invited {len(names)} speaker{'s' if len(names) != 1 else ''} to '{e.get('title')}' "
                       f"on {e.get('date')} at {e.get('slot')}.")
    if not events and world.sent:
        bullets.append(f"Sent {len(world.sent)} email{'s' if len(world.sent) != 1 else ''}.")
    if world.budget_limit is not None:
        diff = world.budget_limit - world.spent
        if diff >= 0:
            bullets.append(f"Total cost {money(world.spent)}, which is {money(diff)} under budget.")
        else:
            bullets.append(f"Total cost {money(world.spent)}, which is {money(-diff)} over budget.")
    if not bullets:
        bullets.append("No bookings, calendar events or emails were made.")
    return bullets
