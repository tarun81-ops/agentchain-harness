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
st.title("Execution harness vs plain ReAct baseline", anchor=False)
st.caption("Same model, temperature, seed, tools, tasks, step budget and context cap. "
           "Success is decided only by the simulator's scorer against final world state.")


@st.cache_data
def load_results() -> pd.DataFrame:
    files = sorted((ROOT / "results").glob("*.csv"))
    return pd.concat(map(pd.read_csv, files), ignore_index=True) if files else pd.DataFrame()


def show_run(title: str, trace: dict):
    with st.container(border=True):
        row = trace["row"]
        st.subheader(title, anchor=False)
        with st.container(horizontal=True):
            st.metric("Scorer verdict", "success" if row["success"] else "failed", border=True)
            st.metric("Agent claimed done", "yes" if trace["claimed_success"] else "no", border=True)
            st.metric("Duplicate side effects", row["duplicate_side_effects"], border=True)
            st.metric("LLM calls", row["steps"], border=True)
        if row["failure_reason"]:
            st.error(f"Failure: {row['failure_reason']}")
        with st.expander("Final world state"):
            st.json(trace["final_state"], expanded=False)
        if trace.get("ledger"):
            with st.expander("Harness ledger"):
                st.json(trace["ledger"], expanded=False)
        for m in trace["messages"]:
            if m["role"] == "assistant":
                for tc in m.get("tool_calls") or []:
                    st.markdown(f"**call** `{tc['function']['name']}` `{tc['function']['arguments']}`")
                if m.get("content"):
                    st.markdown(f"**agent:** {m['content']}")
            elif m["role"] == "tool":
                st.code(m["content"][:1500], language="json", wrap_lines=True)
            elif m["role"] == "user":
                st.info(m["content"][:1500])


results, traces, live = st.tabs(["Results", "Trace viewer", "Run live (dev tasks)"])

with results:
    df = load_results()
    if df.empty:
        st.info("No results yet. Run `python -m eval.run --split dev` first.")
    else:
        s = summarize(df)
        st.dataframe(s, hide_index=True, alt="Completion, duplicates, violations and cost per split and mode")
        st.bar_chart(s, x="split", y="completion_rate", color="mode", stack=False,
                     alt="Scorer-verified completion rate of baseline and harness per split")
        st.markdown("**Paired outcomes (same task and seed)**")
        st.dataframe(paired(df), hide_index=True, alt="Pairs only the harness solved versus only the baseline solved")
        with st.expander("Raw runs"):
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
                    st.warning(f"No {mode} trace for this run.")

with live:
    from eval.run import load_tasks, run_one  # noqa: E402
    import config  # noqa: E402
    from agents.llm import LLM  # noqa: E402

    tasks = {t["id"]: t for t in load_tasks("dev")}
    tid = st.selectbox("Dev task", list(tasks))
    st.caption(tasks[tid]["instruction"])
    seed = st.number_input("Seed", min_value=0, value=0, step=1)
    if st.button("Run baseline and harness", type="primary"):
        cfg = config.load()
        if not cfg.api_key:
            st.error("LLM_API_KEY is not set in .env")
        else:
            left, right = st.columns(2)
            tmp = ROOT / "results" / "live"
            for col, mode in ((left, "baseline"), (right, "harness")):
                with col, st.spinner(f"Running {mode}..."):
                    run_one(tasks[tid], "dev", int(seed), mode, lambda: LLM(cfg), cfg, tmp)
                    show_run(mode, json.loads((tmp / f"{tid}__s{int(seed)}__{mode}.json").read_text(encoding="utf-8")))
