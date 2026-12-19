"""task x seed x {baseline, harness} -> results/<split>.csv (+ one JSON trace per run).

    python -m eval.run --split dev --seeds 0 1 2
    python -m eval.run --split heldout --seeds 0 1 2 --final   # only once the harness is frozen

Resumable: rows already in the CSV are skipped. Modes alternate per task/seed so rate-limit
or provider drift hits both modes alike."""
import argparse
import csv
import json
import time
from pathlib import Path

from openai import RateLimitError

import config
from agents import baseline
from agents.llm import LLM
from harness import runner
from sim.env import Env
from sim.scorer import score

FIELDS = ["task_id", "split", "seed", "mode", "success", "false_success", "duplicate_side_effects",
          "constraint_violations", "steps", "input_tokens", "output_tokens", "wall_time_s", "failure_reason"]
AGENTS = {"baseline": baseline.run, "harness": runner.run}


def load_tasks(split: str) -> list:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path("tasks", split).glob("*.json"))]


def run_one(task, split, seed, mode, make_llm, cfg=None, trace_dir: Path | None = None) -> dict:
    env, llm = Env(task, seed), make_llm()
    t0 = time.time()
    try:
        out = AGENTS[mode](task, env, llm, cfg)
    except RateLimitError:  # quota ran out: stop without writing a row, so a resume re-runs it for both modes
        raise
    except Exception as e:  # other provider/API errors count as a failed run for that mode, never dropped
        out = {"claimed_success": False, "reason": f"error: {type(e).__name__}: {e}"[:300], "messages": []}
    wall = round(time.time() - t0, 2)
    s = score(env)
    row = {"task_id": task["id"], "split": split, "seed": seed, "mode": mode, "success": int(s["success"]),
           "false_success": int(out["claimed_success"] and not s["success"]),
           "duplicate_side_effects": s["duplicate_side_effects"], "constraint_violations": s["constraint_violations"],
           "steps": llm.calls, "input_tokens": llm.input_tokens, "output_tokens": llm.output_tokens,
           "wall_time_s": wall,
           "failure_reason": "" if s["success"] else ";".join(filter(None, [out.get("reason")] + s["failures"]))}
    if trace_dir:
        trace_dir.mkdir(parents=True, exist_ok=True)
        w = env.world
        (trace_dir / f"{task['id']}__s{seed}__{mode}.json").write_text(json.dumps({
            "row": row, "claimed_success": out["claimed_success"], "score": s, "ledger": out.get("ledger"),
            "final_state": {"bookings": w.bookings, "events": w.events, "sent": w.sent, "spent": w.spent},
            "messages": out["messages"]}, indent=1, default=str), encoding="utf-8")
    return row


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "heldout"], default="dev")
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--modes", nargs="+", choices=list(AGENTS), default=list(AGENTS))
    ap.add_argument("--tasks", nargs="*", help="only these task ids")
    ap.add_argument("--final", action="store_true", help="required for the held-out split")
    a = ap.parse_args(argv)
    if a.split == "heldout" and not a.final:
        ap.error("held-out tasks run only for the final evaluation, after the harness is frozen: add --final")

    cfg = config.load()
    out = Path("results", f"{a.split}.csv")
    done = set()
    if out.exists():
        done = {(r["task_id"], r["seed"], r["mode"]) for r in csv.DictReader(out.open(encoding="utf-8"))}
    new = not out.exists()
    with out.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        for task in load_tasks(a.split):
            if a.tasks and task["id"] not in a.tasks:
                continue
            for seed in a.seeds:
                for mode in a.modes:
                    if (task["id"], str(seed), mode) in done:
                        continue
                    for attempt in range(4):  # a per-minute quota clears in ~60s; a daily one fails all 4 and stops the run
                        try:
                            row = run_one(task, a.split, seed, mode, lambda: LLM(cfg), cfg, Path("results", "traces", a.split))
                            break
                        except RateLimitError:
                            if attempt == 3:
                                raise
                            print(f"rate limited, retrying {task['id']} s{seed} {mode} in 65s", flush=True)
                            time.sleep(65)
                    w.writerow(row)
                    f.flush()
                    print(f"{row['task_id']:<36} s{seed} {mode:<8} success={row['success']} "
                          f"dup={row['duplicate_side_effects']} steps={row['steps']} {row['failure_reason']}")


if __name__ == "__main__":
    main()
