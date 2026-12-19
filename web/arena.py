"""Background runs for the web app. A run is task x modes x trials on Nemotron 3 Ultra, executed one after another in a
thread (so rate limits hit every mode alike, and modes alternate per trial as in eval.run). Every LLM call,
tool call and harness decision is appended to the run's event list, which the browser follows over
Server-Sent Events. Finished runs are saved to results/web/<id>.json and listed as history.

Success comes only from the simulator's scorer. A custom instruction has no ground truth, so its runs are
recorded as unscored (success = None) rather than guessed."""
import csv
import dataclasses
import io
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

import config
from agents.llm import LLM, BudgetExceeded
from eval.run import TRANSIENT, load_tasks, run_one
from harness import runner

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "results" / "web"
TASKS = {t["id"]: t for t in load_tasks("dev") + load_tasks("demo")}  # never the sealed held-out split
MODES = ("baseline", "harness")
LIMITS = ("max_steps", "max_wall_s", "max_total_tokens", "max_tool_calls", "max_context_tokens")
STOPPED = ("error:", "loop_abort", "max_", "cancelled")  # run ended by an error or a limit, not by the agent


def _cut(x, n=600):
    s = x if isinstance(x, str) else json.dumps(x, default=str)
    return s if len(s) <= n else s[:n] + f"... [{len(s) - n} more chars]"


class Run:
    def __init__(self, spec: dict, rid: str | None = None):
        self.id = rid or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.spec, self.status, self.created = spec, "queued", time.time()
        self.events, self.records = [], []
        self.cond, self.cancelled = threading.Condition(), False

    def emit(self, kind: str, **data):
        with self.cond:
            self.events.append({"i": len(self.events), "t": round(time.time() - self.created, 2), "kind": kind, **data})
            self.cond.notify_all()

    def doc(self) -> dict:
        return {"id": self.id, "spec": self.spec, "status": self.status, "created": self.created,
                "records": self.records, "metrics": metrics(self.records, self.spec.get("prices", {})),
                "events": self.events}


class Arena:
    def __init__(self, runs_dir: Path = RUNS_DIR):
        self.dir, self.live = runs_dir, {}

    # ---- spec ---------------------------------------------------------------------------------------------
    def normalize(self, b: dict) -> dict:
        tid = str(b.get("task", ""))
        if tid not in TASKS:
            raise ValueError("pick a preset task or environment")
        instruction = str(b.get("instruction") or "").strip()
        if len(instruction) > 2000:
            raise ValueError("instruction is limited to 2000 characters")
        cfg = config.load()
        if not cfg.api_key:
            raise ValueError("NVIDIA_API_KEY is not set in .env")
        modes = [m for m in MODES if m in b.get("modes", MODES)]
        if not modes:
            raise ValueError("pick baseline, harness or both")
        trials = int(b.get("trials") or 1)
        if not 1 <= trials <= 10:
            raise ValueError("trials must be 1-10")
        features = [f for f in b.get("features", list(runner.FEATURES)) if f in runner.FEATURES]
        limits = {k: v for k, v in (b.get("limits") or {}).items() if v not in (None, "")}
        for k, v in limits.items():
            if float(v) < 0:
                raise ValueError(f"{k} must be >= 0")
        custom = bool(instruction) and instruction != TASKS[tid]["instruction"]
        return {"task": tid, "instruction": instruction if custom else TASKS[tid]["instruction"], "scored": not custom,
                # one model only; kept as a list so records and metrics read the same as before
                "models": [cfg.model], "model_names": {cfg.model: "Nemotron 3 Ultra"},
                "prices": {cfg.model: [_price("NEMOTRON_PRICE_IN"), _price("NEMOTRON_PRICE_OUT")]},
                "sampling": {"temperature": cfg.temperature, "top_p": cfg.top_p, "seed": cfg.seed,
                             "reasoning_effort": cfg.reasoning_effort, "max_tokens": cfg.max_tokens},
                "modes": modes, "trials": trials, "features": features, "limits": limits,
                "label": str(b.get("label") or "")[:80]}

    def task_for(self, spec: dict) -> dict:
        t = dict(TASKS[spec["task"]], instruction=spec["instruction"])
        if not spec["scored"]:  # same world and faults, but no ground truth for a user-written goal
            t["postconditions"], t["id"] = [], "custom"
            t["faults"] = [{**f, "postconditions": []} if f["type"] == "goal_change" else f for f in t["faults"]]
        return t

    # ---- runs ---------------------------------------------------------------------------------------------
    def start(self, body: dict) -> dict:
        run = Run(self.normalize(body))
        self.live[run.id] = run
        threading.Thread(target=self._execute, args=(run,), daemon=True).start()
        return {"id": run.id}

    def cancel(self, body: dict) -> dict:
        run = self.live.get(str(body.get("id")))
        if not run:
            raise KeyError("no such active run")
        run.cancelled = True
        return {"id": run.id, "cancelling": True}

    def _hook(self, run: Run, tag: dict):
        def wrap(env, llm):
            call, chat = env.call, llm.chat

            def tool(name, args):
                r = call(name, args)
                run.emit("tool", **tag, tool=name, args=_cut(args, 300), result=_cut(r),
                         side_effect=name in env.side_effecting, error="error" in r,
                         status=str(r.get("status", "")))
                return r

            def ask(messages, tools=None, schema=None):
                if run.cancelled:
                    raise BudgetExceeded("cancelled")
                purpose = "agent" if tools else "harness check"
                run.emit("llm_call", **tag, purpose=purpose, step=llm.calls + 1)
                m = chat(messages, tools, schema)
                run.emit("llm_response", **tag, purpose=purpose, content=_cut(m["content"], 1500),
                         reasoning=_cut(m.get("reasoning") or "", 1500),
                         tool_calls=[f'{c["function"]["name"]}({_cut(c["function"]["arguments"], 200)})'
                                     for c in m["tool_calls"]],
                         tokens=llm.input_tokens + llm.output_tokens, calls=llm.calls)
                return m
            env.call, llm.chat = tool, ask
        return wrap

    def _execute(self, run: Run):
        s, task = run.spec, self.task_for(run.spec)
        run.status = "running"
        run.emit("task_received", instruction=s["instruction"], scored=s["scored"],
                 total=s["trials"] * len(s["models"]) * len(s["modes"]))
        try:
            for seed in range(s["trials"]):
                for mid in s["models"]:
                    modes = s["modes"] if seed % 2 == 0 else s["modes"][::-1]
                    for mode in modes:
                        if run.cancelled:
                            raise BudgetExceeded("cancelled")
                        self._one(run, task, seed, mid, mode)
            run.status = "cancelled" if run.cancelled else "done"
        except BudgetExceeded:
            run.status = "cancelled"
        except Exception as e:  # bad config etc.: end the run visibly instead of a silent dead thread
            run.status = "error"
            run.emit("error", message=f"{type(e).__name__}: {e}"[:400])
        run.emit("finished", status=run.status, metrics=metrics(run.records, s["prices"]))
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{run.id}.json").write_text(json.dumps(run.doc(), default=str), encoding="utf-8")
        self.live.pop(run.id, None)

    def _one(self, run: Run, task: dict, seed: int, mid: str, mode: str):
        s = run.spec
        tag = {"model": mid, "mode": mode, "seed": seed}
        base = config.load()
        cfg = dataclasses.replace(base, **{k: type(getattr(base, k))(v) for k, v in s["limits"].items() if k in LIMITS})
        run.emit("run_start", **tag, model_name=s["model_names"][mid], n=len(run.records) + 1)
        tok = runner.SINK.set(lambda name, attrs: run.emit("harness", **tag, name=name, **attrs))
        try:
            for attempt in range(3):
                try:
                    rec = run_one(task, "web", seed, mode, lambda: LLM(cfg), cfg, features=s["features"],
                                  full=True, wrap=self._hook(run, tag))
                    break
                except TRANSIENT as e:  # provider trouble: retry, and never count it against either mode
                    run.emit("error", **tag, message=f"provider: {type(e).__name__}, retry {attempt + 1}/2")
                    if attempt == 2:
                        rec = {"row": {"success": None, "failure_reason": f"provider: {type(e).__name__}"},
                               "claimed_success": False, "provider_error": True, "messages": []}
                    else:
                        time.sleep(20)
        finally:
            runner.SINK.reset(tok)
        row = rec["row"]
        if not s["scored"] and not rec.get("provider_error"):
            row = {**row, "success": None, "false_success": None,
                   "failure_reason": "unscored (custom instruction): " + (row.get("failure_reason") or "")}
        rec = {**rec, **tag, "row": row, "model_name": s["model_names"][mid]}
        run.records.append(rec)
        run.emit("run_end", **tag, success=row.get("success"), claimed=rec["claimed_success"],
                 reason=row.get("failure_reason", ""), duplicates=row.get("duplicate_side_effects"),
                 steps=row.get("steps"), wall=row.get("wall_time_s"), final_state=rec.get("final_state"),
                 ledger=rec.get("ledger"))

    # ---- reading ------------------------------------------------------------------------------------------
    def get(self, rid: str) -> dict:
        if rid in self.live:
            return self.live[rid].doc()
        if not re.fullmatch(r"[0-9a-z-]{8,40}", rid or "") or not (p := self.dir / f"{rid}.json").exists():
            raise KeyError("unknown run")
        return json.loads(p.read_text(encoding="utf-8"))

    def history(self) -> list:
        docs = [r.doc() for r in self.live.values()]
        for p in sorted(self.dir.glob("*.json"), reverse=True)[:200]:
            if p.stem not in self.live:
                docs.append(json.loads(p.read_text(encoding="utf-8")))
        return [{"id": d["id"], "created": d["created"], "status": d["status"], "spec": d["spec"],
                 "runs": len(d["records"]), "metrics": d["metrics"]} for d in docs]

    def stream(self, rid: str, start: int = 0):
        """Yields events from index `start`, waiting for new ones until the run has finished."""
        run = self.live.get(rid)
        if not run:
            yield from self.get(rid)["events"][start:]
            return
        i = start
        while True:
            with run.cond:
                if i >= len(run.events) and rid in self.live:
                    run.cond.wait(15)
                batch = run.events[i:]
            if not batch:
                if rid not in self.live:
                    return
                yield None  # keep-alive
                continue
            i += len(batch)
            yield from batch
            if batch[-1]["kind"] == "finished":
                return

    def csv(self, rid: str) -> str:
        d = self.get(rid)
        out = io.StringIO()
        cols = ["model", "model_name", "mode", "seed", "success", "claimed_success", "false_success",
                "duplicate_side_effects", "constraint_violations", "faults_fired", "steps", "input_tokens",
                "output_tokens", "wall_time_s", "failure_reason"]
        w = csv.DictWriter(out, cols, extrasaction="ignore")
        w.writeheader()
        for r in d["records"]:
            w.writerow({**r["row"], **{k: r.get(k) for k in ("model", "model_name", "mode", "seed",
                                                              "claimed_success", "faults_fired")}})
        return out.getvalue()


def _price(var: str) -> float | None:
    """Optional $ per 1M tokens, for cost per successful task."""
    v = os.getenv(var)
    return float(v) if v else None


def metrics(records: list, prices: dict) -> list:
    """One row per model x mode. Provider failures are excluded from every rate; unscored runs give None rates."""
    groups = {}
    for r in records:
        if not r.get("provider_error"):
            groups.setdefault((r["model"], r["mode"]), []).append(r)
    out = []
    for (mid, mode), rs in groups.items():
        rows, n = [r["row"] for r in rs], len(rs)
        scored = [x for x in rows if x.get("success") is not None]
        wins = sum(x["success"] for x in scored)
        faulted = [r["row"] for r in rs if r.get("faults_fired") and r["row"].get("success") is not None]
        tin, tout = sum(x["input_tokens"] for x in rows), sum(x["output_tokens"] for x in rows)
        pin, pout = (prices.get(mid) or [None, None])
        cost = (tin * pin + tout * pout) / 1e6 if pin is not None and pout is not None else None
        rate = lambda k, xs: round(k / len(xs), 3) if xs else None  # noqa: E731
        out.append({
            "model": mid, "model_name": rs[0].get("model_name", mid), "mode": mode, "runs": n,
            "completed": wins if scored else None, "completion_rate": rate(wins, scored),
            "false_success": sum(bool(x.get("false_success")) for x in scored),
            "duplicate_rate": rate(sum(x["duplicate_side_effects"] > 0 for x in rows), rows),
            "duplicates": sum(x["duplicate_side_effects"] for x in rows),
            "failure_rate": rate(sum(any(s in (x.get("failure_reason") or "") for s in STOPPED) for x in rows), rows),
            "recovery_rate": rate(sum(x["success"] for x in faulted), faulted),
            "avg_time_s": round(sum(x["wall_time_s"] for x in rows) / n, 1),
            "avg_tokens": round((tin + tout) / n), "avg_llm_calls": round(sum(x["steps"] for x in rows) / n, 1),
            "tokens_per_success": round((tin + tout) / wins) if wins else None,
            "cost_usd": round(cost, 4) if cost is not None else None,
            "cost_per_success": round(cost / wins, 4) if cost is not None and wins else None,
        })
    return out
