"""Web app: baseline vs harness.   python -m web.server   ->  http://127.0.0.1:8000"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from agents.llm import LLM  # noqa: E402
from eval.report import paired, summarize  # noqa: E402
from eval.run import load_tasks, run_one  # noqa: E402
from harness import runner  # noqa: E402
from sim.env import Env  # noqa: E402

TRACES = ROOT / "results" / "traces"
LIVE = ROOT / "results" / "live"
TASKS = {t["id"]: t for t in load_tasks("dev")}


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


def live(body: dict) -> dict:
    task, seed = TASKS[body["task"]], int(body.get("seed", 0))
    cfg = config.load()
    if not cfg.api_key:
        raise ValueError("LLM_API_KEY is not set in .env")
    for mode in ("baseline", "harness"):
        run_one(task, "dev", seed, mode, lambda: LLM(cfg), cfg, LIVE)
    return read_pair(LIVE, task["id"], f"s{seed}")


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
        raise ValueError("LLM_API_KEY is not set in .env")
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
        self.end_headers()
        self.wfile.write(body)

    def handle_api(self, fn, *args):
        try:
            self.send(200, json.dumps(fn(*args), default=str).encode())
        except (KeyError, ValueError) as e:
            self.send(400, json.dumps({"error": str(e)}).encode())
        except Exception as e:  # provider/network errors: show them instead of a dead request
            self.send(500, json.dumps({"error": f"{type(e).__name__}: {e}"[:500]}).encode())

    def do_GET(self):
        u = urlparse(self.path)
        routes = {
            "/api/summary": summary,
            "/api/runs": runs,
            "/api/tasks": lambda: [{"id": t["id"], "instruction": t["instruction"]} for t in TASKS.values()],
            "/api/trace": lambda: trace(parse_qs(u.query)),
        }
        if u.path in routes:
            return self.handle_api(routes[u.path])
        if u.path in ("/", "/index.html"):
            return self.send(200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
        self.send(404, b'{"error": "not found"}')

    def do_POST(self):
        fn = {"/api/run": live, "/api/ask": ask}.get(urlparse(self.path).path)
        if not fn:
            return self.send(404, b'{"error": "not found"}')
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self.send(400, b'{"error": "bad json"}')
        self.handle_api(fn, body)


def main(port: int = 8000):
    print(f"http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8000)
