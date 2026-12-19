"""Task ledger (SQLite): original instruction, goal, constraints, subgoals and updates.
Rendered into every prompt, so instructions can't scroll out of the context window."""
import json
import re
import sqlite3

PLAN_PROMPT = ("Read the task below and extract a plan. Reply with only JSON of the form\n"
               '{"goal": "<one sentence>", "constraints": ["<hard limit, e.g. a budget, capacity or '
               'required time>"], "subgoals": ["<concrete outcome that can be checked in tool state>"]}\n'
               "Task: ")


def obj(**props) -> dict:
    """A strict JSON Schema object (every property required, nothing extra) for structured model replies."""
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


STR, STRS, INTS = {"type": "string"}, {"type": "array", "items": {"type": "string"}}, {"type": "array", "items": {"type": "integer"}}
PLAN_SCHEMA = obj(goal=STR, constraints=STRS, subgoals=STRS)


def parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None


def _strs(xs):
    return [x if isinstance(x, str) else json.dumps(x) for x in (xs if isinstance(xs, list) else [])]


def plan(llm, instruction: str) -> dict:
    p = parse_json(llm.chat([{"role": "user", "content": PLAN_PROMPT + instruction}], schema=PLAN_SCHEMA)["content"]) or {}
    return {"goal": str(p.get("goal") or instruction), "constraints": _strs(p.get("constraints")),
            "subgoals": _strs(p.get("subgoals")) or [instruction]}


class Ledger:
    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS task(id INTEGER PRIMARY KEY CHECK (id = 1),
                                            instruction TEXT, goal TEXT, constraints TEXT);
            CREATE TABLE IF NOT EXISTS subgoals(id INTEGER PRIMARY KEY, text TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS updates(id INTEGER PRIMARY KEY, text TEXT);""")

    def save(self, p: dict, instruction: str | None = None):
        """Replace goal/constraints/subgoals. Subgoals are strings or {"text", "status"}."""
        with self.conn:
            if instruction is not None:
                self.conn.execute("INSERT OR REPLACE INTO task VALUES (1, ?, ?, ?)",
                                  (instruction, p["goal"], json.dumps(p["constraints"])))
            else:
                self.conn.execute("UPDATE task SET goal = ?, constraints = ?", (p["goal"], json.dumps(p["constraints"])))
            self.conn.execute("DELETE FROM subgoals")
            for s in p["subgoals"]:
                text, status = (s, "pending") if isinstance(s, str) else (str(s.get("text", "")), s.get("status", "pending"))
                self.conn.execute("INSERT INTO subgoals(text, status) VALUES (?, ?)",
                                  (text, "done" if status == "done" else "pending"))

    def add_update(self, text: str):
        with self.conn:
            self.conn.execute("INSERT INTO updates(text) VALUES (?)", (text,))

    def mark_done(self, numbers):
        """`numbers` are 1-based positions as shown in render()."""
        ids = [r[0] for r in self.conn.execute("SELECT id FROM subgoals ORDER BY id")]
        with self.conn:
            for n in numbers:
                if isinstance(n, int) and 1 <= n <= len(ids):
                    self.conn.execute("UPDATE subgoals SET status = 'done' WHERE id = ?", (ids[n - 1],))

    def get(self) -> dict:
        ins, goal, cons = self.conn.execute("SELECT instruction, goal, constraints FROM task").fetchone()
        subs = self.conn.execute("SELECT text, status FROM subgoals ORDER BY id").fetchall()
        ups = [r[0] for r in self.conn.execute("SELECT text FROM updates ORDER BY id")]
        return {"instruction": ins, "goal": goal, "constraints": json.loads(cons),
                "subgoals": [{"text": t, "status": s} for t, s in subs], "updates": ups}

    def render(self) -> str:
        d = self.get()
        lines = ["## Task ledger (kept by the execution harness; authoritative)",
                 f"Original instruction: {d['instruction']}", f"Current goal: {d['goal']}"]
        if d["updates"]:
            lines += ["Updates received since the task started (they override the original where they conflict):"]
            lines += [f"- {u}" for u in d["updates"]]
        lines += ["Constraints:"] + [f"- {c}" for c in d["constraints"] or ["(none stated)"]]
        lines += ["Subgoals:"] + [f"{i}. [{s['status']}] {s['text']}" for i, s in enumerate(d["subgoals"], 1)]
        return "\n".join(lines)
