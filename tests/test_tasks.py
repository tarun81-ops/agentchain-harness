"""Every task file must load and must not be trivially 'solved' by doing nothing.
Generic check only: no task contents are inspected here."""
import glob
import json

import pytest

from sim.env import Env
from sim.scorer import score


@pytest.mark.parametrize("path", sorted(glob.glob("tasks/*/*.json")))
def test_task_loads_and_empty_run_fails(path):
    task = json.load(open(path, encoding="utf-8"))
    assert {"id", "instruction", "world", "postconditions"} <= task.keys()
    assert not score(Env(task, 0))["success"]
