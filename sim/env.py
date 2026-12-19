"""One task instance: world + tools + faults. Agents only ever touch `call`."""
from sim.faults import Faults
from sim.tools import REGISTRY
from sim.world import World


class Env:
    def __init__(self, task: dict, seed: int):
        self.task, self.seed = task, seed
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
        self.world.tick()
        if name not in self.tools:
            return {"error": f"unknown tool {name!r}"}
        try:
            result = self.tools[name]["fn"](self.world, **args)
        except TypeError as e:
            return {"error": f"bad arguments: {e}"}
        return self.faults.apply(self, name, result)
