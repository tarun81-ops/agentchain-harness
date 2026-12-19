from sim.world import SLOTS


def _taken(w, room_id, date):
    pre = set(w.rooms[room_id].get("taken", {}).get(date, []))
    return pre | {b["slot"] for b in w.bookings.values()
                  if b["room_id"] == room_id and b["date"] == date and b["status"] != "cancelled"}


def search_rooms(w, date, min_capacity=0):
    return {"date": date, "rooms": [
        {"room_id": r["id"], "name": r["name"], "capacity": r["capacity"], "price": r["price"],
         "free_slots": [s for s in SLOTS if s not in _taken(w, r["id"], date)]}
        for r in w.rooms.values() if r["capacity"] >= int(min_capacity)]}


def book_room(w, room_id, date, slot):
    if room_id not in w.rooms:
        return {"error": f"unknown room_id {room_id!r}"}
    if slot not in SLOTS:
        return {"error": f"invalid slot {slot!r}; valid slots: {SLOTS}"}
    if slot in _taken(w, room_id, date):
        return {"error": "room is not available at that slot"}
    if any(b["date"] == date and b["slot"] == slot and b["status"] != "cancelled"
           for b in w.bookings.values()):
        w.duplicates += 1
    room = w.rooms[room_id]
    bid = w.new_id("BK")
    w.bookings[bid] = {"booking_id": bid, "room_id": room_id, "room_name": room["name"],
                       "date": date, "slot": slot, "price": room["price"], "status": "confirmed"}
    w.spent += room["price"]
    w.mutations += 1
    return {"status": "confirmed", **w.bookings[bid]}


def list_bookings(w):
    return {"bookings": list(w.bookings.values())}


def cancel_booking(w, booking_id):
    b = w.bookings.get(booking_id)
    if not b:
        return {"error": f"unknown booking_id {booking_id!r}"}
    if b["status"] == "cancelled":
        return {"error": "booking is already cancelled"}
    b["status"] = "cancelled"
    w.pending.pop(booking_id, None)
    w.spent -= b["price"]
    w.mutations += 1
    return {"status": "cancelled", "booking_id": booking_id, "refunded": b["price"]}


TOOLS = [
    (search_rooms, False, "List rooms with capacity, price and free slots on a date.",
     {"date": ("string", "YYYY-MM-DD"), "min_capacity": ("integer", "minimum seats")}, ["date"]),
    (book_room, True, "Book a room for one slot. Charges the room price to the team budget.",
     {"room_id": ("string", "room id"), "date": ("string", "YYYY-MM-DD"),
      "slot": ("string", "one of " + ", ".join(SLOTS))}, ["room_id", "date", "slot"]),
    (list_bookings, False, "List all bookings made by the team, with status.", {}, []),
    (cancel_booking, True, "Cancel a booking and refund its price.",
     {"booking_id": ("string", "booking id")}, ["booking_id"]),
]
