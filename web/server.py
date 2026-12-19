"""Agent Arena web app on NVIDIA Nemotron 3 Ultra: runs, live monitor, benchmarks.   python -m web.server   ->  http://127.0.0.1:8000
Binds to 127.0.0.1 only: it starts paid model calls. The API key stays in .env and is never sent to the browser."""
import dataclasses
import itertools
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from agents.llm import LLM  # noqa: E402
from eval.report import paired, summarize  # noqa: E402
from harness import runner  # noqa: E402
from sim.env import Env  # noqa: E402
from sim.tools import REGISTRY  # noqa: E402
from web import arena as arena_mod  # noqa: E402
from web import harness_app  # noqa: E402

TRACES = ROOT / "results" / "traces"
APP_DIR = ROOT / "web" / "app"
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".json": "application/json",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
_arena = None
_harness = None


def arena() -> arena_mod.Arena:
    global _arena
    if _arena is None:
        _arena = arena_mod.Arena()
    return _arena


def harness() -> harness_app.TaskService:
    global _harness
    if _harness is None:
        _harness = harness_app.TaskService()
    return _harness


def records(df: pd.DataFrame) -> list:
    return json.loads(df.to_json(orient="records"))  # NaN -> null


def summary() -> dict:
    files = sorted((ROOT / "results").glob("*.csv"))
    if not files:
        return {"summary": [], "paired": []}
    df = pd.concat(map(pd.read_csv, files), ignore_index=True)
    return {"summary": records(summarize(df)), "paired": records(paired(df))}


def runs() -> list:
    return sorted({(f.parent.name, *f.name.split("__")[:2]) for f in TRACES.rglob("*.json")})


def read_pair(folder: Path, task_id: str, seed: str) -> dict:
    out = {}
    for mode in ("baseline", "harness"):
        p = folder / f"{task_id}__{seed}__{mode}.json"
        out[mode] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    return out


def trace(q: dict) -> dict:
    key = (q.get("split", [""])[0], q.get("task", [""])[0], q.get("seed", [""])[0])
    if key not in runs():  # only names we listed ourselves reach the filesystem
        raise KeyError("unknown run")
    return read_pair(TRACES / key[0], key[1], key[2])


def tasks() -> list:
    out = []
    for t in arena_mod.TASKS.values():
        tools = sorted(n for n, x in REGISTRY.items() if x["group"] is None or x["group"] in t.get("tools", []))
        out.append({"id": t["id"], "instruction": t["instruction"], "tools": tools,
                    "faults": [f["type"] + " on " + f["tool"] for f in t.get("faults", [])],
                    "constraints": t.get("constraints", {})})
    return out


def test_model() -> dict:
    """One tiny Nemotron call: proves the key, endpoint and model work, and that tool calling parses."""
    cfg = config.load()
    if not cfg.api_key:
        raise ValueError("NVIDIA_API_KEY is not set in .env")
    llm = LLM(dataclasses.replace(cfg, max_tokens=1024))
    t0 = time.time()
    m = llm.chat([{"role": "user", "content": "Call the ping tool with ok=true."}],
                 [{"type": "function", "function": {"name": "ping", "description": "connectivity check",
                   "parameters": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}}}])
    return {"status": "ok", "tool_call": bool(m["tool_calls"]), "seconds": round(time.time() - t0, 1),
            "tokens": llm.input_tokens + llm.output_tokens}


def meta() -> dict:
    c = config.load()
    return {"model": {"id": c.model, "name": "NVIDIA Nemotron 3 Ultra", "endpoint": urlparse(c.base_url).netloc,
                      "key_configured": bool(c.api_key), "temperature": c.temperature, "top_p": c.top_p,
                      "seed": c.seed, "reasoning_effort": c.reasoning_effort, "max_tokens": c.max_tokens,
                      "timeout": c.timeout},
            "features": runner.FEATURES,
            "limits": {"max_steps": c.max_steps, "max_wall_s": c.max_wall_s, "max_total_tokens": c.max_total_tokens,
                       "max_tool_calls": c.max_tool_calls, "max_context_tokens": c.max_context_tokens}}


class WebEnv(Env):
    """Only the live web tools: a free-form question has no rooms, calendar or inbox."""
    @property
    def tools(self) -> dict:
        return {n: t for n, t in super().tools.items() if t["group"] == "web"}


SEARCH_PROMPT = ("Answer the question below using the web tools (web_answer, web_scrape). Name the sources "
                 "you relied on. When you are finished, reply 'DONE: ' followed by the full answer.\n\nQuestion: {q}")


def ask(body: dict) -> dict:
    q = str(body.get("query", "")).strip()
    if not q or len(q) > 500:
        raise ValueError("query must be 1-500 characters")
    cfg = config.load()
    if not cfg.api_key:
        raise ValueError("NVIDIA_API_KEY is not set in .env")
    task = {"id": "search", "tools": ["web"], "world": {}, "faults": [], "postconditions": [],
            "instruction": SEARCH_PROMPT.format(q=q)}
    llm = LLM(cfg)
    out = runner.run(task, WebEnv(task, 0), llm, cfg)
    final = next((m["content"] for m in reversed(out["messages"])
                  if m["role"] == "assistant" and m.get("content")), "")
    answer = final.split(":", 1)[1].strip() if final.strip().upper().startswith(("DONE", "FAILED")) else final
    return {"answer": answer, "claimed_success": out["claimed_success"], "reason": out["reason"],
            "steps": llm.calls, "tokens": llm.input_tokens + llm.output_tokens,
            "messages": out["messages"], "ledger": out["ledger"]}


class Handler(BaseHTTPRequestHandler):
    def send(self, code: int, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # keep the console readable; SSE requests would flood it
        if "/api/events" not in self.path and "/api/task/events" not in self.path:
            super().log_message(fmt, *args)

    def handle_api(self, fn, *args):
        try:
            self.send(200, json.dumps(fn(*args), default=str).encode())
        except (KeyError, ValueError) as e:
            self.send(400, json.dumps({"error": str(e)}).encode())
        except Exception as e:  # provider/network errors: show them instead of a dead request
            self.send(500, json.dumps({"error": f"{type(e).__name__}: {e}"[:500]}).encode())

    def _stream(self, stream_fn, rid: str, start: int):
        """Server-Sent Events: one `data:` line per run event, comments as keep-alives."""
        try:
            gen = stream_fn(rid, start)
            first = next(gen, "end")
        except KeyError as e:
            return self.send(404, json.dumps({"error": str(e)}).encode())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            for ev in [] if first == "end" else itertools.chain([first], gen):
                self.wfile.write(b": keep-alive\n\n" if ev is None else f"data: {json.dumps(ev, default=str)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"event: end\ndata: {}\n\n")
        except (BrokenPipeError, ConnectionResetError):
            pass  # browser closed the tab

    def events(self, rid: str, start: int):
        return self._stream(arena().stream, rid, start)

    def task_events(self, rid: str, start: int):
        return self._stream(harness().stream, rid, start)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        routes = {
            "/api/summary": summary,
            "/api/runs": runs,
            "/api/tasks": tasks,
            "/api/meta": meta,
            "/api/history": lambda: arena().history(),
            "/api/run": lambda: arena().get(q.get("id", "")),
            "/api/trace": lambda: trace(parse_qs(u.query)),
            "/api/keys": lambda: harness().list_keys(),
            "/api/tasks/recent": lambda: harness().history(),
            "/api/task": lambda: harness().get(q.get("id", "")),
        }
        if u.path == "/api/events":
            return self.events(q.get("id", ""), int(q.get("from") or 0))
        if u.path == "/api/task/events":
            return self.task_events(q.get("id", ""), int(q.get("from") or 0))
        if u.path == "/api/export":
            try:
                body = arena().csv(q.get("id", "")).encode()
            except KeyError as e:
                return self.send(404, json.dumps({"error": str(e)}).encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="arena-{q["id"]}.csv"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if u.path in routes:
            return self.handle_api(routes[u.path])
        if u.path in ("/", "/index.html", "/app", "/app/"):
            return self.send(200, (APP_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path in ("/arena", "/arena/"):
            return self.send(200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path.startswith("/app/") or u.path.startswith("/js/") or u.path in ("/styles.css", "/config.js"):
            asset = u.path[len("/app/"):] if u.path.startswith("/app/") else u.path.lstrip("/")
            target = (APP_DIR / asset).resolve()
            if APP_DIR.resolve() in target.parents and target.is_file():
                return self.send(200, target.read_bytes(),
                                 MIME.get(target.suffix.lower(), "application/octet-stream"))
        self.send(404, b'{"error": "not found"}')

    def do_POST(self):
        fn = {"/api/ask": ask, "/api/runs/start": lambda b: arena().start(b),
              "/api/runs/cancel": lambda b: arena().cancel(b),
              "/api/model/test": lambda b: test_model(),
              "/api/keys": lambda b: harness().save_key(b),
              "/api/keys/test": lambda b: harness().test_key(b),
              "/api/keys/remove": lambda b: harness().remove_key(b),
              "/api/tasks/start": lambda b: harness().start(b),
              "/api/tasks/cancel": lambda b: harness().cancel(b)}.get(urlparse(self.path).path)
        if not fn:
            return self.send(404, b'{"error": "not found"}')
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self.send(400, b'{"error": "bad json"}')
        self.handle_api(fn, body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def main(port: int = 8000):
    print(f"http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else int(os.getenv("PORT") or 8000))
