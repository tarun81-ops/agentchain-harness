"""Static, read-only results site for Vercel.   python -m web.export_site   ->  site/data.json + site/traces/
The live app (web/server.py) needs a long-running process, threads and disk writes, which Vercel functions do not
give; this exports the committed benchmark so the dashboard (site/index.html) needs no server at all."""
import json
import shutil
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.report import paired, summarize  # noqa: E402

SITE = ROOT / "site"
FAULTS = {"timeout_after_success": "Times out after succeeding", "ambiguous_status": "Ambiguous 'pending' status",
          "goal_change": "Requirement changes mid-task", "noisy_output": "Noisy tool output",
          "prompt_injection": "Prompt injection in tool output", "lost_write": "Write silently lost"}
# ponytail: the committed CSVs are the Gemini measurement (README). Edit when the dev split is re-run on Nemotron.
MODEL = "gemini-3.5-flash-lite"
NOTE = "Earlier measurement, before the switch to Nemotron 3 Ultra. The dev split is to be re-run on Nemotron."


def records(df: pd.DataFrame) -> list:
    return json.loads(df.to_json(orient="records"))


def build(out: Path = SITE) -> dict:
    df = pd.concat(map(pd.read_csv, sorted((ROOT / "results").glob("*.csv"))), ignore_index=True)
    df["failure_reason"] = df["failure_reason"].fillna("")
    tasks = {}
    for split in df["split"].unique():
        for p in sorted((ROOT / "tasks" / split).glob("*.json")):
            t = json.loads(p.read_text(encoding="utf-8"))
            tasks[t["id"]] = {"id": t["id"], "split": split, "instruction": t["instruction"],
                              "faults": sorted({FAULTS.get(f["type"], f["type"]) for f in t.get("faults", [])})}
    traces = out / "traces"
    shutil.rmtree(traces, ignore_errors=True)
    traces.mkdir(parents=True)
    for p in (ROOT / "results" / "traces").rglob("*.json"):
        shutil.copyfile(p, traces / p.name)
    data = {"model": MODEL, "note": NOTE, "seeds": int(df["seed"].nunique()),
            "summary": records(summarize(df)), "paired": records(paired(df)),
            "tasks": [t for t in tasks.values() if t["id"] in set(df["task_id"])],
            "runs": records(df.drop(columns=["split"])),
            "traces": sorted(p.name for p in traces.glob("*.json"))}
    (out / "data.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


if __name__ == "__main__":
    d = build()
    print(f"site/data.json: {len(d['runs'])} runs, {len(d['tasks'])} tasks, {len(d['traces'])} traces")
