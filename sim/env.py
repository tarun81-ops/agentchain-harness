"""One task instance: world + tools + faults. Agents only ever touch `call`."""
import json

from opentelemetry import trace

from agents.llm import BudgetExceeded
from sim.faults import Faults
from sim.tools import REGISTRY
from sim.world import World

tracer = trace.get_tracer(__name__)


class Env:
    def __init__(self, task: dict, seed: int, max_tool_calls: int = 0):
        self.task, self.seed, self.max_tool_calls = task, seed, max_tool_calls
        self.world = World(task["world"], seed)
        self.postconditions = task["postconditions"]
        self.constraints = task.get("constraints", {})
        self.faults = Faults(task.get("faults", []), seed)

    @property
    def tools(self) -> dict:
        groups = set(self.task.get("tools", []))
        return {n: t for n, t in REGISTRY.items() if t["group"] is None or t["group"] in groups}

    def tool_schemas(self) -> list:
        return [t["schema"] for t in self.tools.values()]

    @property
    def side_effecting(self) -> set:
        return {name for name, t in self.tools.items() if t["side_effect"]}

    def call(self, name: str, args: dict) -> dict:
        with tracer.start_as_current_span(f"tool.{name}") as span:
            result = self._call(name, args)
            span.set_attributes({"tool.name": name, "tool.side_effect": name in self.side_effecting,
                                 "tool.error": "error" in result, "tool.status": str(result.get("status", "")),
                                 "tool.args": json.dumps(args, default=str)[:500],
                                 "tool.result": json.dumps(result, default=str)[:500]})
            return result

    def _call(self, name: str, args: dict) -> dict:
        if self.max_tool_calls and self.world.calls >= self.max_tool_calls:
            raise BudgetExceeded("max_tool_calls")
        self.world.tick()
        if name not in self.tools:
            return {"error": f"unknown tool {name!r}"}
        if (lost := self.faults.before(name, args)) is not None:
            return lost
        try:
            result = self.tools[name]["fn"](self.world, **args)
        except TypeError as e:
            return {"error": f"bad arguments: {e}"}
        return self.faults.apply(self, name, result)
