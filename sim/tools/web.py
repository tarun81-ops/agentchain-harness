"""Read-only live web tools backed by Olostep (https://docs.olostep.com/sdks/python).

Record/replay keeps trials comparable: the first live response for a given call is saved to
fixtures/olostep/<key>.json and every later identical call (baseline or harness, any seed)
gets that same saved response. OLOSTEP_MODE:
  record (default)  cached response if present, else call Olostep live and save it
  replay            cached response only; a miss is a tool error (no network, no credits)
  live              always call Olostep, never save
"""
import hashlib
import json
import os
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "olostep"
MAX_CHARS = 8000  # ponytail: hard cap on scraped page text; the runner shortens further for the harness

_client = None


def _olostep():
    global _client
    if _client is None:
        from olostep import Olostep  # imported lazily so the simulator runs without the SDK installed
        if not os.getenv("OLOSTEP_API_KEY"):
            raise RuntimeError("OLOSTEP_API_KEY is not set")
        _client = Olostep()
    return _client


def _key(fn: str, arg: str) -> str:
    # ponytail: exact match on the normalised argument; a reworded question is a new live call
    return hashlib.sha256(f"{fn}\n{' '.join(arg.lower().split())}".encode()).hexdigest()[:16]


def _cached(fn: str, arg: str, fetch) -> dict:
    mode = os.getenv("OLOSTEP_MODE", "record")
    path = FIXTURES / f"{_key(fn, arg)}.json"
    if mode != "live" and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["result"]
    if mode == "replay":
        return {"error": f"no recorded web response for this {fn} call (OLOSTEP_MODE=replay)"}
    try:
        result = fetch()
    except Exception as e:  # SDK errors, missing key, network: surface to the agent like any tool error
        return {"error": f"web request failed: {type(e).__name__}: {e}"}
    if mode == "record":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fn": fn, "arg": arg, "result": result}, indent=2), encoding="utf-8")
    return result


def web_answer(w, question):
    def fetch():
        a = _olostep().answers.create(task=question)
        return {"answer": a.answer, "sources": list(a.sources or [])}
    return _cached("web_answer", question, fetch)


def web_scrape(w, url):
    def fetch():
        text = _olostep().scrapes.create(url_to_scrape=url, formats=["markdown"]).markdown_content or ""
        return {"url": url, "markdown": text[:MAX_CHARS], "truncated": len(text) > MAX_CHARS}
    return _cached("web_scrape", url, fetch)


TOOLS = [
    (web_answer, False, "Search the live web and get a short answer with source URLs.",
     {"question": ("string", "the question to answer")}, ["question"]),
    (web_scrape, False, "Read a web page and return its text as markdown.",
     {"url": ("string", "full https URL")}, ["url"]),
]
