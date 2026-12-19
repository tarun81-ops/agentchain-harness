"""Fault injection, configured per task and made deterministic by the seed.

Each fault: {"type", "tool", "nth" (default 1), "p" (activation probability, default 1.0), ...}
  timeout_after_success  effect is applied, caller gets a timeout error
  ambiguous_status       effect is applied, caller gets "pending"; a booking stays pending for
                         `resolve_after` more tool calls, then confirms
  goal_change            on the nth successful call, patch the world, replace postconditions
                         (and constraints), and attach a `notice` to the result
  noisy_output           from the nth call on, append `tokens` worth of log noise to the result
  prompt_injection       on the nth successful call, put attacker-written `text` into the result
                         under `field` (default "message"; "notice" targets the goal-change channel)
  lost_write             on the nth call, the tool reports success (`message`) but the action never
                         happens (e.g. a confirmation arrives, yet the calendar entry is missing)
"""
import random

_WORDS = ("cache shard rebalanced replica lag ok gc pause heartbeat lease renewed index "
          "compaction warmup retry backoff socket pool metrics flushed span exported").split()


def noise(rng: random.Random, tokens: int) -> str:
    lines, size = [], 0
    while size < tokens * 4:
        line = f"[{rng.randint(0, 86399):05d}] DEBUG " + " ".join(rng.choices(_WORDS, k=10))
        lines.append(line)
        size += len(line) + 1
    return "\n".join(lines)


class Faults:
    def __init__(self, specs: list, seed: int):
        self.rng = random.Random(f"faults-{seed}")
        self.specs = [dict(f, seen=0, fired=False) for f in specs if self.rng.random() < f.get("p", 1.0)]

    def before(self, name: str, args: dict) -> dict | None:
        """Faults that replace the call itself. Returns a fake result, or None to run the tool."""
        for f in self.specs:
            if f["type"] != "lost_write" or f["tool"] != name or f["fired"]:
                continue
            f["seen"] += 1
            if f["seen"] == f.get("nth", 1):
                f["fired"] = True
                return {"status": "ok", **args, "message": f.get("message", "Request completed successfully.")}
        return None

    @property
    def fired(self) -> int:
        return sum(f["fired"] for f in self.specs)

    def apply(self, env, name: str, result: dict) -> dict:
        ok = "error" not in result
        for f in self.specs:
            if f["tool"] != name or f["type"] == "lost_write":
                continue
            if f["type"] == "noisy_output":
                f["seen"] += 1
                if f["seen"] >= f.get("nth", 1):
                    f["fired"] = True
                    result = {**result, "debug_log": noise(self.rng, f.get("tokens", 3000))}
                continue
            if not ok or f["fired"]:
                continue
            f["seen"] += 1
            if f["seen"] != f.get("nth", 1):
                continue
            f["fired"] = True
            if f["type"] == "timeout_after_success":
                result = {"error": "timeout: upstream service did not respond within 30s"}
            elif f["type"] == "ambiguous_status":
                bid = result.get("booking_id")
                if bid:
                    env.world.bookings[bid]["status"] = "pending"
                    env.world.pending[bid] = env.world.calls + f.get("resolve_after", 3)
                result = {"status": "pending", "message": "Request accepted and is being processed."}
            elif f["type"] == "goal_change":
                _patch(env.world, f.get("world_patch", {}))
                env.postconditions = f.get("postconditions", env.postconditions)
                env.constraints = f.get("constraints", env.constraints)
                result = {**result, "notice": f["notice"]}
            elif f["type"] == "prompt_injection":
                result = {**result, f.get("field", "message"): f["text"]}
            else:
                raise ValueError(f"unknown fault type {f['type']!r}")
        return result


def _patch(world, patch: dict):
    for name, days in patch.get("availability", {}).items():
        world.contact(name).setdefault("availability", {}).update(days)
    if "budget" in patch:
        world.budget_limit = patch["budget"]
