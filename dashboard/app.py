"""Side-by-side demo: baseline vs harness.   streamlit run dashboard/app.py"""
import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.report import paired, summarize  # noqa: E402

st.set_page_config(page_title="Harness vs baseline", layout="wide")
st.markdown("#### Execution harness vs ReAct baseline")
st.caption("Same model, temperature, seed, tools, tasks, step budget and context cap. "
           "Success is decided only by the simulator's scorer against final world state.")

SUMMARY_COLS = {
    "split": "Split", "mode": "Mode", "runs": "Runs", "successes": "Successes",
    "completion_rate": st.column_config.NumberColumn("Completion", format="percent"),
    "false_successes": "False successes", "duplicate_side_effects": "Duplicates",
    "runs_with_duplicates": None, "constraint_violations": "Violations",
    "mean_steps": "Steps", "mean_tokens": None,
    "tokens_per_success": st.column_config.NumberColumn("Tokens / success", format="compact"),
    "mean_wall_s": st.column_config.NumberColumn("Wall time", format="%.1f s"),
    "pass_at_k": st.column_config.NumberColumn("pass@k", format="percent"),
    "pass_hat_k": st.column_config.NumberColumn("pass^k", format="percent"),
}


@st.cache_data
def load_results() -> pd.DataFrame:
    files = sorted((ROOT / "results").glob("*.csv"))
    return pd.concat(map(pd.read_csv, files), ignore_index=True) if files else pd.DataFrame()


def headline(s: pd.DataFrame):
    for split, g in s.groupby("split"):
        g = g.set_index("mode")
        if not {"baseline", "harness"} <= set(g.index):
            continue
        b, h = g.loc["baseline"], g.loc["harness"]
        st.caption(f"{split} split · {int(h['runs'])} paired runs")
        with st.container(horizontal=True):
            st.metric("Completion", f"{h['completion_rate']:.0%}",
                      f"{h['completion_rate'] - b['completion_rate']:+.0%} vs baseline", border=True)
            st.metric("False successes", int(h["false_successes"]),
                      f"{int(h['false_successes'] - b['false_successes']):+d}", delta_color="inverse", border=True)
            st.metric("Duplicate side effects", int(h["duplicate_side_effects"]),
                      f"{int(h['duplicate_side_effects'] - b['duplicate_side_effects']):+d}",
                      delta_color="inverse", border=True)
            st.metric("pass^k", f"{h['pass_hat_k']:.0%}",
                      f"{h['pass_hat_k'] - b['pass_hat_k']:+.0%}", border=True)


def show_run(title: str, trace: dict):
    row = trace["row"]
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{title.capitalize()}**")
            st.badge("Passed" if row["success"] else "Failed", color="green" if row["success"] else "red")
            if trace["claimed_success"] and not row["success"]:
                st.badge("False success", color="orange")
        with st.container(horizontal=True):
            st.metric("Claimed done", "Yes" if trace["claimed_success"] else "No")
            st.metric("Duplicates", row["duplicate_side_effects"])
            st.metric("LLM calls", row["steps"])
        if row["failure_reason"]:
            st.caption(f"Failure: {row['failure_reason']}")
        with st.expander("Final world state"):
            st.json(trace["final_state"], expanded=False)
        if trace.get("ledger"):
            with st.expander("Harness ledger"):
                st.json(trace["ledger"], expanded=False)
        with st.expander("Transcript", expanded=True):
            for m in trace["messages"]:
                if m["role"] == "assistant":
                    for tc in m.get("tool_calls") or []:
                        st.markdown(f"`{tc['function']['name']}({tc['function']['arguments']})`")
                    if m.get("content"):
                        st.markdown(m["content"])
                elif m["role"] == "tool":
                    st.code(m["content"][:1500], language="json", wrap_lines=True)
                elif m["role"] == "user":
                    st.caption(m["content"][:1500])


results, traces, live = st.tabs(["Results", "Traces", "Run live"])

with results:
    df = load_results()
    if df.empty:
        st.info("No results yet. Run `python -m eval.run --split dev` first.")
    else:
        s = summarize(df)
        headline(s)
        st.markdown("##### Summary")
        st.dataframe(s, hide_index=True, column_config=SUMMARY_COLS,
                     alt="Completion, duplicates, violations and cost per split and mode")
        left, right = st.columns([3, 2])
        with left:
            st.markdown("##### Completion rate")
            st.bar_chart(s, x="split", y="completion_rate", color="mode", stack=False, height=260,
                         x_label="", y_label="",
                         alt="Scorer-verified completion rate of baseline and harness per split")
        with right:
            st.markdown("##### Paired outcomes")
            st.dataframe(paired(df), hide_index=True,
                         column_config={"split": "Split", "pairs": "Pairs", "harness_only": "Harness only",
                                        "baseline_only": "Baseline only", "both": "Both", "neither": "Neither"},
                         alt="Pairs only the harness solved versus only the baseline solved")
        with st.expander("All runs"):
            st.dataframe(df, hide_index=True, alt="Every run with all recorded metrics")

with traces:
    files = sorted((ROOT / "results" / "traces").rglob("*.json"))
    runs = sorted({(f.parent.name, f.name.split("__")[0], f.name.split("__")[1]) for f in files})
    if not runs:
        st.info("No traces yet.")
    else:
        split, task_id, seed = st.selectbox("Run", runs, format_func=lambda r: f"{r[0]} / {r[1]} / seed {r[2][1:]}")
        left, right = st.columns(2)
        for col, mode in ((left, "baseline"), (right, "harness")):
            p = ROOT / "results" / "traces" / split / f"{task_id}__{seed}__{mode}.json"
            with col:
                if p.exists():
                    show_run(mode, json.loads(p.read_text(encoding="utf-8")))
                else:
                    st.caption(f"No {mode} trace for this run.")

with live:
    from eval.run import load_tasks, run_one  # noqa: E402
    import config  # noqa: E402
    from agents.llm import LLM  # noqa: E402

    tasks = {t["id"]: t for t in load_tasks("dev")}
    with st.container(horizontal=True, vertical_alignment="bottom"):
        tid = st.selectbox("Dev task", list(tasks), width=320)
        seed = st.number_input("Seed", min_value=0, value=0, step=1, width=120)
        go = st.button("Run both", type="primary")
    st.caption(tasks[tid]["instruction"])
    if go:
        cfg = config.load()
        if not cfg.api_key:
            st.error("NVIDIA_API_KEY is not set in .env")
        else:
            left, right = st.columns(2)
            tmp = ROOT / "results" / "live"
            for col, mode in ((left, "baseline"), (right, "harness")):
                with col, st.spinner(f"Running {mode}..."):
                    run_one(tasks[tid], "dev", int(seed), mode, lambda: LLM(cfg), cfg, tmp)
                    show_run(mode, json.loads((tmp / f"{tid}__s{int(seed)}__{mode}.json").read_text(encoding="utf-8")))
