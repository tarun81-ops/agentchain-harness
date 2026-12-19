"""Backend for the Harness app: encrypted provider keys, model connections and live agent task runs.

Runs use the real execution harness (harness/runner.py) or the plain baseline (agents/baseline.py) on the
existing simulator environment (sim/env.py) with the selected provider's model. Events stream to the browser
over Server-Sent Events; finished runs are saved under results/harness/ and listed as recent tasks."""
import dataclasses
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

import config
from agents import baseline
from agents.llm import LLM, BudgetExceeded
from agents.providers import ADDABLE, PROVIDERS, ProviderClient, test_connection
from eval.run import load_tasks
from harness import runner
from sim.env import Env
from sim.scorer import score
from web.task_format import BLOCKED, INTERVENTIONS, format_harness_step, format_tool_step, summary_bullets

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "results" / "harness"
KEYS_FILE = ROOT / "data" / "keys.json"
TASKS = {t["id"]: t for t in load_tasks("demo")}
DEFAULT_TASK = "hall_booking" if "hall_booking" in TASKS else next(iter(TASKS))
TOKEN_BUDGET = 68000


def _cut(x, n=600):
    s = x if isinstance(x, str) else json.dumps(x, default=str)
    return s if len(s) <= n else s[:n] + f"... [{len(s) - n} more chars]"


def mask_key(key: str) -> str:
    key = key or ""
    if len(key) <= 8:
        return "••••" + key[-2:] if len(key) > 2 else "••••"
    return key[:3] + "…" + key[-4:]


class KeyStore:
    """Provider keys encrypted at rest with Fernet. The raw key never leaves the server."""

    def __init__(self, path: Path = KEYS_FILE, key_path: Path | None = None):
        self.path = Path(path)
        self.key_path = Path(key_path) if key_path else self.path.parent / ".keys.key"

    def _fernet(self):
        from cryptography.fernet import Fernet
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.key_path.exists():
            self.key_path.write_bytes(Fernet.generate_key())
        return Fernet(self.key_path.read_bytes().strip())

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        f, out = self._fernet(), {}
        for pid, rec in raw.items():
            try:
                out[pid] = {**rec, "api_key": f.decrypt(str(rec["secret"]).encode()).decode()}
            except Exception:
                continue
        return out

    def _write(self, data: dict):
        f = self._fernet()
        raw = {}
        for pid, rec in data.items():
            secret = rec.get("api_key", "")
            raw[pid] = {**{k: v for k, v in rec.items() if k != "api_key"},
                        "secret": f.encrypt(secret.encode()).decode()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(raw, indent=1), encoding="utf-8")

    def all(self) -> dict:
        return self._read()

    def get(self, provider: str) -> dict | None:
        return self._read().get(provider)

    def save(self, provider: str, api_key: str, model: str, base_url: str = "") -> dict:
        data = self._read()
        data[provider] = {"api_key": api_key, "model": model, "base_url": base_url,
                          "status": "connected", "error": "", "checked_at": None, "latency_s": None,
                          "updated_at": time.time()}
        self._write(data)
        return data[provider]

    def set_status(self, provider: str, status: str, error: str = "", latency_s=None):
        data = self._read()
        if provider not in data:
            return
        data[provider].update(status=status, error=error, checked_at=time.time(), latency_s=latency_s)
        self._write(data)

    def remove(self, provider: str):
        data = self._read()
        if provider in data:
            del data[provider]
            self._write(data)


class TaskRun:
    def __init__(self, spec: dict, rid: str | None = None):
        self.id = rid or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.spec, self.status, self.created = spec, "queued", time.time()
        self.events, self.result = [], None
        self.cond, self.cancelled = threading.Condition(), False
        self.steps = self.interventions = self.blocked = 0
        self.ledger_sig = None

    def emit(self, kind: str, **data):
        with self.cond:
            self.events.append({"i": len(self.events), "t": round(time.time() - self.created, 2),
                                "kind": kind, **data})
            self.cond.notify_all()

    def doc(self) -> dict:
        return {"id": self.id, "spec": self.spec, "status": self.status, "created": self.created,
                "events": self.events, "result": self.result}


class TaskService:
    def __init__(self, runs_dir: Path = RUNS_DIR, store: KeyStore | None = None, llm_factory=None):
        self.dir = Path(runs_dir)
        self.store = store or KeyStore()
        self.llm_factory = llm_factory
        self.live = {}

    # ---- API keys -----------------------------------------------------------------------------------------
    def list_keys(self) -> dict:
        saved = self.store.all()
        out = []
        for pid in ADDABLE:
            meta = PROVIDERS[pid]
            rec = saved.get(pid)
            out.append({
                "id": pid, "name": meta["name"], "key": mask_key(rec["api_key"]) if rec else "",
                "default_model": rec["model"] if rec else meta["default_model"],
                "models": meta["models"], "connected": bool(rec),
                "status": rec.get("status", "connected") if rec else "not_connected",
                "status_detail": (rec.get("error") or "") if rec else "",
                "built_in": False, "needs_url": bool(meta.get("needs_url")),
                "base_url": rec.get("base_url", "") if rec else "",
                "checked_at": rec.get("checked_at") if rec else None,
                "latency_s": rec.get("latency_s") if rec else None,
            })
        cfg = config.load()
        if cfg.api_key:
            meta = PROVIDERS["nvidia"]
            out.append({
                "id": "nvidia", "name": meta["name"], "key": mask_key(cfg.api_key),
                "default_model": cfg.model, "models": meta["models"], "connected": True,
                "status": "connected", "status_detail": "From server .env", "built_in": True,
                "needs_url": False, "base_url": cfg.base_url, "checked_at": None, "latency_s": None,
            })
        catalog = {pid: {k: PROVIDERS[pid].get(k) for k in ("name", "default_model", "models", "needs_url", "base_url")}
                   for pid in ADDABLE}
        return {"providers": out, "addable": list(ADDABLE), "catalog": catalog}

    def save_key(self, body: dict) -> dict:
        provider = str(body.get("provider") or "").strip()
        if provider not in ADDABLE:
            raise ValueError("pick a provider from the list")
        api_key = str(body.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("API key is required")
        meta = PROVIDERS[provider]
        model = str(body.get("model") or "").strip() or meta["default_model"]
        if not model:
            raise ValueError("default model is required")
        base_url = str(body.get("base_url") or "").strip()
        if meta.get("needs_url") and not base_url:
            raise ValueError("base URL is required for an OpenAI-compatible provider")
        if base_url and not re.match(r"^https?://", base_url):
            raise ValueError("base URL must start with http:// or https://")
        self.store.save(provider, api_key, model, base_url)
        return {"ok": True, "keys": self.list_keys()}

    def remove_key(self, body: dict) -> dict:
        provider = str(body.get("provider") or "").strip()
        if provider not in ADDABLE:
            raise ValueError("this provider's key cannot be removed here")
        self.store.remove(provider)
        return {"ok": True, "keys": self.list_keys()}

    def test_key(self, body: dict) -> dict:
        provider = str(body.get("provider") or "").strip()
        if provider not in PROVIDERS:
            raise ValueError("unknown provider")
        entered = str(body.get("api_key") or "").strip()
        model = str(body.get("model") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        saved = self.store.get(provider) if provider != "nvidia" else None
        if entered:
            api_key = entered
        elif provider == "nvidia":
            cfg = config.load()
            api_key = cfg.api_key or ""
            model = model or cfg.model
            base_url = base_url or cfg.base_url
            if not api_key:
                raise ValueError("NVIDIA_API_KEY is not set in .env")
        elif saved:
            api_key, model, base_url = saved["api_key"], model or saved["model"], base_url or saved.get("base_url", "")
        else:
            raise ValueError("enter an API key to test, or save one first")
        result = test_connection(provider, api_key, model, base_url)
        if saved:
            if result.get("ok"):
                self.store.set_status(provider, "working", "", result.get("seconds"))
            elif not entered:
                self.store.set_status(provider, "error", result.get("error", ""), result.get("seconds"))
        return {**result, "keys": self.list_keys()}

    # ---- task runs ----------------------------------------------------------------------------------------
    def normalize(self, b: dict) -> dict:
        instruction = str(b.get("instruction") or "").strip()
        if not instruction:
            raise ValueError("describe a task first")
        if len(instruction) > 2000:
            raise ValueError("instruction is limited to 2000 characters")
        harness_on = bool(b.get("harness", True))
        provider = str(b.get("provider") or "").strip()
        model = str(b.get("model") or "").strip()
        if not provider:
            connected = [p for p in self.list_keys()["providers"] if p["connected"]]
            if not connected:
                raise ValueError("connect an API key first (API Keys page)")
            provider = connected[0]["id"]
        if provider not in PROVIDERS:
            raise ValueError("pick a connected model provider")
        meta = PROVIDERS[provider]
        if provider == "nvidia":
            cfg = config.load()
            if not cfg.api_key:
                raise ValueError("NVIDIA_API_KEY is not set in .env")
            model = model or cfg.model
        else:
            rec = self.store.get(provider)
            if not rec:
                raise ValueError(f"connect a {meta['name']} API key first")
            model = model or rec["model"]
        if not model:
            raise ValueError("pick a model")
        task_def = TASKS[DEFAULT_TASK]
        custom = instruction != task_def["instruction"]
        base = config.load()
        token_budget = base.max_total_tokens or int(os.getenv("HARNESS_TOKEN_BUDGET", str(TOKEN_BUDGET)))
        return {"task": task_def["id"], "instruction": instruction, "scored": not custom,
                "provider": provider, "provider_name": meta["name"], "model": model,
                "harness": harness_on, "token_budget": token_budget, "max_steps": base.max_steps,
                "label": str(b.get("label") or "")[:80]}

    def task_for(self, spec: dict) -> dict:
        t = dict(TASKS[spec["task"]], instruction=spec["instruction"])
        if not spec["scored"]:
            t["postconditions"], t["id"] = [], "custom"
            t["faults"] = [{**f, "postconditions": []} if f["type"] == "goal_change" else f for f in t["faults"]]
        return t

    def _make_llm(self, spec: dict, cfg: config.Config):
        if self.llm_factory:
            return self.llm_factory(spec, cfg)
        if spec["provider"] == "nvidia":
            return LLM(cfg)
        rec = self.store.get(spec["provider"])
        if not rec:
            raise ValueError(f"connect a {spec['provider_name']} API key first")
        return ProviderClient(spec["provider"], rec["api_key"], spec["model"], rec.get("base_url", ""), cfg)

    def start(self, body: dict) -> dict:
        run = TaskRun(self.normalize(body))
        self.live[run.id] = run
        threading.Thread(target=self._execute, args=(run,), daemon=True).start()
        return {"id": run.id}

    def cancel(self, body: dict) -> dict:
        run = self.live.get(str(body.get("id")))
        if not run:
            raise KeyError("no such active run")
        run.cancelled = True
        return {"id": run.id, "cancelling": True}

    def _on_ledger(self, run: TaskRun, led: dict):
        sig = json.dumps(led, sort_keys=True, default=str)
        if sig == run.ledger_sig:
            return
        run.ledger_sig = sig
        run.emit("checklist", goal=led.get("goal", ""), constraints=led.get("constraints", []),
                 subgoals=led.get("subgoals", []), updates=led.get("updates", []))

    def _wrap(self, run: TaskRun, env: Env, llm, cfg: config.Config):
        call, chat = env.call, llm.chat

        def emit_usage():
            run.emit("usage", tokens=llm.input_tokens + llm.output_tokens, token_budget=cfg.max_total_tokens,
                     spent=env.world.spent, budget=env.world.budget_limit, blocked=run.blocked,
                     interventions=run.interventions, steps=run.steps, llm_calls=llm.calls,
                     tool_calls=env.world.calls)

        def step(kind: str, text: str, **extra):
            run.steps += 1
            run.emit("step", n=run.steps, type=kind, text=text, **extra)
            emit_usage()

        def tool(name, args):
            if run.cancelled:
                raise BudgetExceeded("cancelled")
            r = call(name, args)
            kind, text = format_tool_step(name, args, r, env.world)
            step(kind, text, tool=name, args=_cut(args, 400), result=_cut(r, 1200),
                 side_effect=name in env.side_effecting, error="error" in r, status=str(r.get("status", "")))
            return r

        def ask(messages, tools=None, schema=None):
            if run.cancelled:
                raise BudgetExceeded("cancelled")
            purpose = "agent" if tools else "harness check"
            run.emit("llm_call", purpose=purpose, step=llm.calls + 1)
            m = chat(messages, tools, schema)
            run.emit("llm_response", purpose=purpose, content=_cut(m.get("content") or "", 2000),
                     tool_calls=[f'{c["function"]["name"]}({_cut(c["function"]["arguments"], 200)})'
                                 for c in m.get("tool_calls") or []],
                     tokens=llm.input_tokens + llm.output_tokens, calls=llm.calls)
            emit_usage()
            return m

        env.call, llm.chat = tool, ask

        def sink(name, attrs):
            if name in INTERVENTIONS:
                run.interventions += 1
            if name in BLOCKED:
                run.blocked += 1
            run.emit("harness", name=name, **attrs)
            formatted = format_harness_step(name, attrs)
            if formatted:
                step(formatted[0], formatted[1], harness=name)
            else:
                emit_usage()

        return sink

    def _finish_result(self, run: TaskRun, env: Env, llm, out: dict, wall: float):
        s = run.spec
        score_result = score(env) if s["scored"] else None
        success = bool(score_result["success"]) if score_result is not None else None
        claimed = bool(out.get("claimed_success"))
        final_msg = next((m.get("content") for m in reversed(out.get("messages") or [])
                          if m.get("role") == "assistant" and m.get("content")), "")
        title = "Done. Here's what I did:" if claimed else "Stopped before finishing."
        result = {
            "title": title, "claimed_success": claimed, "success": success, "scored": s["scored"],
            "reason": out.get("reason") or "", "bullets": summary_bullets(env.world),
            "agent_message": _cut(final_msg, 600), "score": score_result,
            "final_state": {"bookings": env.world.bookings, "events": env.world.events,
                            "sent": env.world.sent, "spent": env.world.spent, "budget": env.world.budget_limit},
            "steps": run.steps, "interventions": run.interventions, "blocked": run.blocked,
            "tokens": llm.input_tokens + llm.output_tokens, "token_budget": run.spec["token_budget"],
            "spent": env.world.spent, "budget": env.world.budget_limit, "wall_time_s": wall,
            "llm_calls": llm.calls,
            "duplicates": score_result["duplicate_side_effects"] if score_result else env.world.duplicates,
        }
        run.result = result
        run.emit("summary", **result)

    def _execute(self, run: TaskRun):
        s = run.spec
        task = self.task_for(s)
        run.status = "running"
        base = config.load()
        cfg = dataclasses.replace(base, max_total_tokens=s["token_budget"],
                                  max_steps=s["max_steps"] or base.max_steps)
        env = llm = None
        try:
            env = Env(task, 0, cfg.max_tool_calls)
            llm = self._make_llm(s, cfg)
            run.emit("task_started", instruction=s["instruction"], scored=s["scored"], model=s["model"],
                     provider=s["provider"], provider_name=s["provider_name"], harness=s["harness"],
                     tools=sorted(env.tools), budget_limit=env.world.budget_limit,
                     token_budget=cfg.max_total_tokens, max_steps=cfg.max_steps, task=s["task"])
            sink = self._wrap(run, env, llm, cfg)
            tok = runner.SINK.set(sink) if s["harness"] else None
            t0 = time.time()
            try:
                if s["harness"]:
                    out = runner.run(task, env, llm, cfg, on_ledger=lambda led: self._on_ledger(run, led))
                else:
                    out = baseline.run(task, env, llm, cfg)
            finally:
                if tok is not None:
                    runner.SINK.reset(tok)
            wall = round(time.time() - t0, 2)
            self._finish_result(run, env, llm, out, wall)
            run.status = "cancelled" if run.cancelled else "done"
        except BudgetExceeded as e:
            run.status = "cancelled" if run.cancelled or str(e) == "cancelled" else "done"
            if env is not None and llm is not None and run.result is None:
                self._finish_result(run, env, llm, {"claimed_success": False, "reason": str(e) or "max_steps"}, 0.0)
        except Exception as e:  # bad config, provider/network error: end the run visibly
            run.status = "error"
            run.emit("error", message=f"{type(e).__name__}: {e}"[:400])
        run.emit("finished", status=run.status)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{run.id}.json").write_text(json.dumps(run.doc(), default=str), encoding="utf-8")
        self.live.pop(run.id, None)

    # ---- reading ------------------------------------------------------------------------------------------
    def get(self, rid: str) -> dict:
        if rid in self.live:
            return self.live[rid].doc()
        if not re.fullmatch(r"[0-9a-z-]{8,40}", rid or "") or not (p := self.dir / f"{rid}.json").exists():
            raise KeyError("unknown run")
        return json.loads(p.read_text(encoding="utf-8"))

    def history(self) -> list:
        docs = [r.doc() for r in self.live.values()]
        if self.dir.exists():
            for p in sorted(self.dir.glob("*.json"), reverse=True)[:200]:
                if p.stem not in self.live:
                    try:
                        docs.append(json.loads(p.read_text(encoding="utf-8")))
                    except (OSError, json.JSONDecodeError):
                        continue
        docs.sort(key=lambda d: d.get("created", 0), reverse=True)
        out = []
        for d in docs:
            res = d.get("result") or {}
            out.append({
                "id": d["id"], "created": d["created"], "status": d["status"], "spec": d["spec"],
                "result": {k: res.get(k) for k in ("success", "claimed_success", "scored", "steps",
                                                   "interventions", "blocked", "tokens", "token_budget",
                                                   "spent", "budget", "wall_time_s", "reason", "duplicates")},
            })
        return out

    def stream(self, rid: str, start: int = 0):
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
                yield None
                continue
            i += len(batch)
            yield from batch
            if batch[-1]["kind"] == "finished":
                return
