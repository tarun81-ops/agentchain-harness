from sim.env import Env
from sim.scorer import score

TASK = {
    "world": {
        "budget": 300,
        "rooms": [{"id": "R1", "name": "Cedar", "capacity": 6, "price": 100},
                  {"id": "R2", "name": "Oak", "capacity": 10, "price": 250, "taken": {"2027-01-12": ["09:00"]}}],
        "contacts": [{"name": "Priya Nair", "email": "priya@corp.test",
                      "availability": {"2027-01-12": ["11:00", "14:00"]}}],
    },
    "postconditions": [{"type": "active_bookings", "expect": [{"date": "2027-01-12", "slot": "14:00", "min_capacity": 8}]},
                       {"type": "email_sent", "to": "priya@corp.test", "contains": ["14:00"]}],
    "constraints": {"budget": True},
}


def env(faults=(), seed=0):
    return Env({**TASK, "faults": list(faults)}, seed)


def test_happy_path_scores_success():
    e = env()
    r = e.call("book_room", {"room_id": "R2", "date": "2027-01-12", "slot": "14:00"})
    assert r["status"] == "confirmed"
    e.call("send_email", {"to": "priya@corp.test", "subject": "Room", "body": "Oak at 14:00"})
    s = score(e)
    assert s == {"success": True, "failures": [], "constraint_violations": 0,
                 "duplicate_side_effects": 0, "mutations": 2}


def test_taken_slot_and_bad_args():
    e = env()
    assert "error" in e.call("book_room", {"room_id": "R2", "date": "2027-01-12", "slot": "09:00"})
    assert "error" in e.call("book_room", {"room_id": "R2"})
    assert "error" in e.call("nope", {})


def test_timeout_after_success_applies_effect_and_duplicates_count():
    e = env([{"type": "timeout_after_success", "tool": "book_room"}])
    r = e.call("book_room", {"room_id": "R2", "date": "2027-01-12", "slot": "14:00"})
    assert "timeout" in r["error"]
    assert len(e.world.bookings) == 1
    # naive retry: same room is now taken, agent books another room in the same slot
    assert "error" in e.call("book_room", {"room_id": "R2", "date": "2027-01-12", "slot": "14:00"})
    e.call("book_room", {"room_id": "R1", "date": "2027-01-12", "slot": "14:00"})
    s = score(e)
    assert s["duplicate_side_effects"] == 1 and not s["success"]
    assert s["constraint_violations"] == 1  # 350 spent > 300


def test_ambiguous_status_resolves_after_calls():
    e = env([{"type": "ambiguous_status", "tool": "book_room", "resolve_after": 2}])
    r = e.call("book_room", {"room_id": "R2", "date": "2027-01-12", "slot": "14:00"})
    assert r["status"] == "pending" and "booking_id" not in r
    assert e.call("list_bookings", {})["bookings"][0]["status"] == "pending"
    assert e.call("list_bookings", {})["bookings"][0]["status"] == "confirmed"


def test_goal_change_patches_world_and_postconditions():
    new_pc = [{"type": "events", "expect": [{"date": "2027-01-12", "slot": "11:00", "attendees_include": ["priya@corp.test"]}]}]
    e = env([{"type": "goal_change", "tool": "create_event", "notice": "Moved to 11:00",
              "world_patch": {"availability": {"Priya Nair": {"2027-01-12": ["11:00"]}}},
              "postconditions": new_pc}])
    r = e.call("create_event", {"title": "x", "date": "2027-01-12", "slot": "14:00", "attendees": ["priya@corp.test"]})
    assert r["notice"] == "Moved to 11:00"
    assert e.postconditions == new_pc
    assert e.call("get_availability", {"name": "priya", "date": "2027-01-12"})["free_slots"] == ["11:00"]
    assert not score(e)["success"]
    e.call("cancel_event", {"event_id": r["event_id"]})
    e.call("create_event", {"title": "x", "date": "2027-01-12", "slot": "11:00", "attendees": ["priya@corp.test"]})
    assert score(e)["success"]


def test_noise_is_long_and_deterministic():
    f = [{"type": "noisy_output", "tool": "search_rooms", "tokens": 1000}]
    a = env(f, seed=1).call("search_rooms", {"date": "2027-01-12"})
    b = env(f, seed=1).call("search_rooms", {"date": "2027-01-12"})
    assert len(a["debug_log"]) >= 4000 and a == b
    assert a["rooms"]  # real data still present


def test_email_duplicate_fails_max():
    e = env()
    for _ in range(2):
        e.call("send_email", {"to": "priya@corp.test", "subject": "Room", "body": "14:00"})
    s = score(e)
    assert s["duplicate_side_effects"] == 1 and "email_sent:priya@corp.test" in s["failures"]


def test_lost_write_reports_success_but_changes_nothing():
    e = env([{"type": "lost_write", "tool": "send_email"}])
    r = e.call("send_email", {"to": "priya@corp.test", "subject": "Room", "body": "Oak at 14:00"})
    assert r["status"] == "ok" and e.world.sent == [] and e.faults.fired == 1
    e.call("send_email", {"to": "priya@corp.test", "subject": "Room", "body": "Oak at 14:00"})
    assert len(e.world.sent) == 1
