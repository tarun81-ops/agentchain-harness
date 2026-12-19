"""task x seed x {baseline, harness} -> results/<split>.csv (+ one JSON trace per run).

    python -m eval.run --split dev --seeds 0 1 2
    python -m eval.run --split heldout --seeds 0 1 2 --final   # only once the harness is frozen

Resumable: rows already in the CSV are skipped. Modes alternate per task/seed so rate-limit
or provider drift hits both modes alike."""
import argparse
import csv
import json
import os
import time
from pathlib import Path

from openai import APIConnectionError, InternalServerError, RateLimitError
from opentelemetry import trace

import config
from agents import baseline
from agents.llm import LLM
from harness import runner
from sim.env import Env
from sim.scorer import score

FIELDS = ["task_id", "split", "seed", "mode", "success", "false_success", "duplicate_side_effects",
          "constraint_violations", "steps", "input_tokens", "output_tokens", "wall_time_s", "failure_reason"]
AGENTS = {"baseline": baseline.run, "harness": runner.run}
tracer = trace.get_tracer(__name__)
# Provider-side trouble, not the agent's: no row is written and the run is retried (timeouts subclass APIConnectionError)
TRANSIENT = (RateLimitError, APIConnectionError, InternalServerError)


def setup_tracing(path: Path):
    """Write every run, LLM call and tool call as an OpenTelemetry span, one JSON object per line.
    With LANGFUSE_SECRET_KEY and LANGFUSE_PROJECT_ID set, the same spans also go to Langfuse over OTLP."""
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor
    path.parent.mkdir(parents=True, exist_ok=True)
    provider = TracerProvider(resource=Resource.create({"service.name": "harness-eval"}))
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(
        out=path.open("a", encoding="utf-8"), formatter=lambda s: s.to_json(indent=None) + "\n")))
    key, project = os.getenv("LANGFUSE_SECRET_KEY"), os.getenv("LANGFUSE_PROJECT_ID")
    if key and project:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        host = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(  # batched: never slows a run down
            endpoint=f"{host}/api/public/otel/v1/traces",
            headers={"Authorization": f"Bearer {key}", "langfuse-project-id": project,
                     "x-langfuse-ingestion-version": "4"})))
        print(f"tracing: also sending spans to Langfuse at {host}")
    trace.set_tracer_provider(provider)  # its atexit shutdown flushes the Langfuse batch
    return provider


def load_tasks(split: str) -> list:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((Path(__file__).resolve().parents[1] / "tasks" / split).glob("*.json"))]


def run_one(task, split, seed, mode, make_llm, cfg=None, trace_dir: Path | None = None,
            features=None, full=False, wrap=None) -> dict:
    """One task x seed x mode inside a `run` span; its LLM and tool calls are child spans.
    Returns the CSV row, or with full=True the whole trace record (row, messages, ledger, final state).
    `features` switches harness mechanisms (None = all); `wrap(env, llm)` lets a caller observe the run."""
    with tracer.start_as_current_span("run", attributes={"task.id": task["id"], "run.split": split,
                                                         "run.seed": seed, "run.mode": mode}) as span:
        rec = _run_one(task, split, seed, mode, make_llm, cfg, trace_dir, features, wrap)
        row = rec["row"]
        span.set_attributes({f"result.{k}": v for k, v in row.items() if k not in ("task_id", "split", "seed", "mode")})
        return rec if full else row


def _run_one(task, split, seed, mode, make_llm, cfg=None, trace_dir=None, features=None, wrap=None) -> dict:
    env, llm = Env(task, seed, cfg.max_tool_calls if cfg else 0), make_llm()
    if wrap:
        wrap(env, llm)
    t0 = time.time()
    try:
        out = runner.run(task, env, llm, cfg, features=features) if mode == "harness" else AGENTS[mode](task, env, llm, cfg)
    except TRANSIENT:  # quota, network or 5xx: stop without writing a row, so a retry or resume re-runs it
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
    w = env.world
    rec = {"row": row, "claimed_success": out["claimed_success"], "score": s, "ledger": out.get("ledger"),
           "faults_fired": env.faults.fired,
           "final_state": {"bookings": w.bookings, "events": w.events, "sent": w.sent, "spent": w.spent},
           "messages": out["messages"]}
    if trace_dir:
        trace_dir.mkdir(parents=True, exist_ok=True)
        (trace_dir / f"{task['id']}__s{seed}__{mode}.json").write_text(
            json.dumps(rec, indent=1, default=str), encoding="utf-8")
    return rec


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
    setup_tracing(Path("results", "otel", f"{a.split}.jsonl"))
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
                        except TRANSIENT as e:
                            if attempt == 3:
                                raise
                            print(f"{type(e).__name__}, retrying {task['id']} s{seed} {mode} in 65s", flush=True)
                            time.sleep(65)
                    w.writerow(row)
                    f.flush()
                    print(f"{row['task_id']:<36} s{seed} {mode:<8} success={row['success']} "
                          f"dup={row['duplicate_side_effects']} steps={row['steps']} {row['failure_reason']}")


if __name__ == "__main__":
    main()
