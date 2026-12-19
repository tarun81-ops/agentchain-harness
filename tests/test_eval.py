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
    assert paired(df).iloc[0][["harness_only", "both"]].tolist() == [1, 1]
