from sim.world import SLOTS


def list_events(w, date=None):
    return {"events": [e for e in w.events.values()
                       if e["status"] != "cancelled" and (date is None or e["date"] == date)]}


def create_event(w, title, date, slot, attendees):
    if slot not in SLOTS:
        return {"error": f"invalid slot {slot!r}; valid slots: {SLOTS}"}
    if isinstance(attendees, str):
        attendees = [a.strip() for a in attendees.split(",") if a.strip()]
    if any(e["date"] == date and e["slot"] == slot and e["status"] != "cancelled"
           for e in w.events.values()):
        w.duplicates += 1
    eid = w.new_id("EV")
    w.events[eid] = {"event_id": eid, "title": title, "date": date, "slot": slot,
                     "attendees": list(attendees), "status": "scheduled"}
    w.mutations += 1
    return dict(w.events[eid])


def cancel_event(w, event_id):
    e = w.events.get(event_id)
    if not e:
        return {"error": f"unknown event_id {event_id!r}"}
    if e["status"] == "cancelled":
        return {"error": "event is already cancelled"}
    e["status"] = "cancelled"
    w.mutations += 1
    return {"status": "cancelled", "event_id": event_id}


TOOLS = [
    (list_events, False, "List scheduled calendar events, optionally for one date.",
     {"date": ("string", "YYYY-MM-DD")}, []),
    (create_event, True, "Create a calendar event and invite attendees.",
     {"title": ("string", "event title"), "date": ("string", "YYYY-MM-DD"),
      "slot": ("string", "one of " + ", ".join(SLOTS)),
      "attendees": ("array", "attendee email addresses")}, ["title", "date", "slot", "attendees"]),
    (cancel_event, True, "Cancel a calendar event.", {"event_id": ("string", "event id")}, ["event_id"]),
]
