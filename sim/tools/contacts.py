def find_contact(w, name):
    c = w.contact(name)
    if not c:
        return {"error": f"no contact matching {name!r}"}
    return {"name": c["name"], "email": c["email"], "role": c.get("role", "")}


def list_contacts(w):
    return {"contacts": [{"name": c["name"], "email": c["email"], "role": c.get("role", "")} for c in w.contacts]}


def get_availability(w, name, date):
    c = w.contact(name)
    if not c:
        return {"error": f"no contact matching {name!r}"}
    return {"name": c["name"], "date": date, "free_slots": c.get("availability", {}).get(date, [])}


TOOLS = [
    (find_contact, False, "Look up a person's email address by name.", {"name": ("string", "name")}, ["name"]),
    (list_contacts, False, "List all contacts with their email and role.", {}, []),
    (get_availability, False, "Get the slots a person is free on a date.",
     {"name": ("string", "name"), "date": ("string", "YYYY-MM-DD")}, ["name", "date"]),
]
