"""Seeded world state: the single source of truth for every tool and for the scorer."""
import copy
import random

SLOTS = ["09:00", "11:00", "14:00", "16:00"]


class World:
    def __init__(self, spec: dict, seed: int):
        spec = copy.deepcopy(spec)
        self.rng = random.Random(seed)
        rooms = spec.get("rooms", [])
        self.rng.shuffle(rooms)  # seed changes listing order, so agents can't rely on position
        self.rooms = {r["id"]: r for r in rooms}
        self.contacts = spec.get("contacts", [])
        self.budget_limit = spec.get("budget")
        self.spent = 0
        self.bookings, self.events, self.sent = {}, {}, []
        self.calls = 0       # every tool call
        self.mutations = 0   # state changes that actually took effect
        self.duplicates = 0  # state changes repeating one that is still in effect
        self.pending = {}    # booking_id -> call number at which it becomes confirmed
        self._ids = 0

    def new_id(self, prefix: str) -> str:
        self._ids += 1
        return f"{prefix}-{self._ids:03d}"

    def tick(self):
        self.calls += 1
        for bid, at in list(self.pending.items()):
            if self.calls >= at:
                self.bookings[bid]["status"] = "confirmed"
                del self.pending[bid]

    def contact(self, name: str):
        name = name.lower().strip()
        return next((c for c in self.contacts
                     if name in c["name"].lower() or name == c["email"].lower()), None)
