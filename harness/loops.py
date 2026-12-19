"""Repeated-action / no-progress detector: the same call over and over with no state change
in between gets a warning, then the run is stopped instead of burning the step budget."""
import json
from collections import Counter

WARN = ("HARNESS: you have made this exact call {n} times with no state change in between. "
        "Repeating it is unlikely to help; use what you already know, try a different approach, or finish.")


class LoopDetector:
    def __init__(self, warn_at: int = 3, abort_at: int = 6):
        self.warn_at, self.abort_at, self.counts = warn_at, abort_at, Counter()

    def reset(self):
        """Call after any state change: repeating a read afterwards is legitimate."""
        self.counts.clear()

    def observe(self, tool: str, args: dict) -> str:
        k = json.dumps([tool, args], sort_keys=True)
        self.counts[k] += 1
        n = self.counts[k]
        return "abort" if n >= self.abort_at else "warn" if n >= self.warn_at else "ok"
