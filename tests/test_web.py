import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from web import server
from web.server import Handler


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


def test_access_token_guards_api_but_not_page(monkeypatch):
    monkeypatch.setenv("HARNESS_TOKEN", "s3cret")
    monkeypatch.setenv("HARNESS_ALLOWED_ORIGINS", "https://app.example")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert b"<html" in urlopen(base + "/").read()  # the page itself stays public
        for req in (Request(base + "/api/summary"), Request(base + "/api/summary?token=wrong"),
                    Request(base + "/api/tasks/cancel", data=b"{}", method="POST")):
            with pytest.raises(HTTPError) as e:
                urlopen(req)
            assert e.value.code == 401
        ok = urlopen(Request(base + "/api/summary", headers={"Authorization": "Bearer s3cret", "Origin": "https://app.example"}))
        assert ok.headers["Access-Control-Allow-Origin"] == "https://app.example"
        other = urlopen(Request(base + "/api/summary?token=s3cret", headers={"Origin": "https://evil.example"}))
        assert other.headers["Access-Control-Allow-Origin"] is None
    finally:
        srv.shutdown()


def test_refuses_public_host_without_token(monkeypatch):
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.delenv("HARNESS_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        server.main(0)
