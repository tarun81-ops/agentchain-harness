import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from tests.fake_llm import FakeLLM
from web import server
from web.server import Handler


def test_ask_runs_query_through_harness_with_only_web_tools(monkeypatch):
    offered = []

    def respond(messages, tools):
        if not tools:  # harness-internal calls (plan, completion check)
            return '{"goal": "answer", "constraints": [], "subgoals": ["answer"]}'
        offered.extend(t["function"]["name"] for t in tools)
        return "DONE: Paris is the capital of France."

    monkeypatch.setenv("NVIDIA_API_KEY", "test")
    monkeypatch.setattr(server, "LLM", lambda cfg: FakeLLM(respond))
    r = server.ask({"query": "capital of France?"})
    assert r["answer"] == "Paris is the capital of France."
    assert offered and set(offered) <= {"web_answer", "web_scrape"}
    with pytest.raises(ValueError):
        server.ask({"query": "  "})


def test_web_api_serves_page_and_rejects_unknown_runs():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert b"<html" in urlopen(base + "/").read()
        assert "summary" in json.load(urlopen(base + "/api/summary"))
        runs = json.load(urlopen(base + "/api/runs"))
        if runs:
            split, task, seed = runs[0]
            pair = json.load(urlopen(f"{base}/api/trace?split={split}&task={task}&seed={seed}"))
            assert set(pair) == {"baseline", "harness"}
        try:
            urlopen(base + "/api/trace?split=..&task=..%2F..%2Fconfig&seed=x")
            raise AssertionError("path outside listed runs was served")
        except HTTPError as e:
            assert e.code == 400
    finally:
        srv.shutdown()
