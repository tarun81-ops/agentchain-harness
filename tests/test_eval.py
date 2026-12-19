import pandas as pd

from eval.report import paired, summarize
from eval.run import FIELDS, load_tasks, main, run_one
from tests.fake_llm import FakeLLM


def test_run_one_counts_false_success(tmp_path):
    task = load_tasks("dev")[0]
    row = run_one(task, "dev", 0, "baseline", lambda: FakeLLM(lambda m, t: "DONE: trust me"), trace_dir=tmp_path)
    assert list(row) == FIELDS
    assert row["success"] == 0 and row["false_success"] == 1 and row["steps"] == 1
    assert list(tmp_path.glob("*.json"))


def test_provider_error_is_a_failed_run_not_a_crash():
    def boom(m, t):
        raise RuntimeError("rate limited")
    row = run_one(load_tasks("dev")[0], "dev", 0, "harness", lambda: FakeLLM(boom))
    assert row["success"] == 0 and "rate limited" in row["failure_reason"]


def test_rate_limit_aborts_instead_of_recording_a_failure():
    import httpx
    import pytest
    from openai import RateLimitError

    def quota(m, t):
        raise RateLimitError("429", response=httpx.Response(429, request=httpx.Request("POST", "http://x")), body=None)
    with pytest.raises(RateLimitError):
        run_one(load_tasks("dev")[0], "dev", 0, "baseline", lambda: FakeLLM(quota))


def test_connection_error_aborts_instead_of_recording_a_failure():
    import httpx
    import pytest
    from openai import APIConnectionError, APITimeoutError

    req = httpx.Request("POST", "http://x")
    for err in (APIConnectionError(request=req), APITimeoutError(request=req)):
        def drop(m, t, err=err):
            raise err
        with pytest.raises(APIConnectionError):
            run_one(load_tasks("dev")[0], "dev", 0, "harness", lambda: FakeLLM(drop))


def test_langfuse_exporter_posts_spans_with_auth_headers(tmp_path, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from eval.run import setup_tracing
    got = []

    class Langfuse(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.path, {k.lower(): v for k, v in self.headers.items()}))  # header names are case-insensitive
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Langfuse)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_PROJECT_ID", "proj-1")
    monkeypatch.setenv("LANGFUSE_HOST", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setattr("eval.run.trace.set_tracer_provider", lambda p: None)  # the global can be set once per process
    provider = setup_tracing(tmp_path / "otel.jsonl")
    provider.get_tracer("t").start_span("run").end()
    provider.shutdown()  # flushes the batch, then stops the exporter
    srv.shutdown()
    path, headers = got[0]
    assert path == "/api/public/otel/v1/traces"
    assert headers["authorization"] == "Bearer sk-lf-test" and headers["langfuse-project-id"] == "proj-1"
    assert (tmp_path / "otel.jsonl").read_text()  # the local file still gets the span


def test_heldout_requires_final_flag():
    import pytest
    with pytest.raises(SystemExit):
        main(["--split", "heldout"])


def test_report_tables():
    df = pd.DataFrame([dict(task_id="t", split="dev", seed=s, mode=m, success=ok, false_success=0,
                            duplicate_side_effects=d, constraint_violations=0, steps=5, input_tokens=100,
                            output_tokens=10, wall_time_s=1.0, failure_reason="")
                       for s, m, ok, d in [(0, "baseline", 0, 1), (0, "harness", 1, 0), (1, "baseline", 1, 0), (1, "harness", 1, 0)]])
    s = summarize(df).set_index("mode")
    assert s.loc["harness", "completion_rate"] == 1.0 and s.loc["baseline", "duplicate_side_effects"] == 1
    assert s.loc["baseline", "tokens_per_success"] == 220
    assert (s.loc["baseline", "pass_at_k"], s.loc["baseline", "pass_hat_k"]) == (1.0, 0.0)  # 1 of 2 seeds
    assert (s.loc["harness", "pass_at_k"], s.loc["harness", "pass_hat_k"]) == (1.0, 1.0)
    assert paired(df).iloc[0][["harness_only", "both"]].tolist() == [1, 1]
