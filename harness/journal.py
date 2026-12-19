"""Action journal: every state-changing call with an idempotency key and its outcome
(ok | uncertain | failed). An exact repeat of a call that already succeeded is not re-sent."""
import hashlib
import json


def _short(x, n=240):
    s = json.dumps(x, default=str)
    return s if len(s) <= n else s[:n] + "..."


class Journal:
    def __init__(self, conn):
        self.conn = conn
        conn.execute("CREATE TABLE IF NOT EXISTS actions(seq INTEGER PRIMARY KEY, key TEXT, tool TEXT, "
                     "args TEXT, status TEXT, result TEXT)")

    @staticmethod
    def key(tool: str, args: dict) -> str:
        return hashlib.sha1(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()[:16]

    def record(self, tool, args, status, result):
        with self.conn:
            self.conn.execute("INSERT INTO actions(key, tool, args, status, result) VALUES (?, ?, ?, ?, ?)",
                              (self.key(tool, args), tool, json.dumps(args), status, json.dumps(result, default=str)))

    def last(self, key: str) -> dict | None:
        r = self.conn.execute("SELECT status, result FROM actions WHERE key = ? ORDER BY seq DESC LIMIT 1",
                              (key,)).fetchone()
        return {"status": r[0], "result": json.loads(r[1])} if r else None

    def used(self, tool: str) -> bool:
        """True if `tool` already made a state change that succeeded or may have (cumulative constraints apply)."""
        return self.conn.execute("SELECT 1 FROM actions WHERE tool = ? AND status != 'failed' LIMIT 1",
                                 (tool,)).fetchone() is not None

    def render(self) -> str:
        rows = self.conn.execute("SELECT tool, args, status, result FROM actions ORDER BY seq").fetchall()
        if not rows:
            return "State-changing actions so far: none."
        notes = {"ok": "succeeded, do not repeat", "failed": "failed",
                 "uncertain": "OUTCOME UNCERTAIN, check state before acting"}
        return "State-changing actions so far:\n" + "\n".join(
            f"- {t} {a} -> {notes[s]}: {_short(json.loads(r))}" for t, a, s, r in rows)
