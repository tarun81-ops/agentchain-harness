"""results/*.csv -> results/report.md + results/success_rate.png

    python -m eval.report
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402


def summarize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(tokens=df.input_tokens + df.output_tokens)
    g = df.groupby(["split", "mode"])
    t = pd.DataFrame({
        "runs": g.size(),
        "successes": g.success.sum(),
        "completion_rate": g.success.mean().round(3),
        "false_successes": g.false_success.sum(),
        "duplicate_side_effects": g.duplicate_side_effects.sum(),
        "runs_with_duplicates": g.duplicate_side_effects.apply(lambda s: int((s > 0).sum())),
        "constraint_violations": g.constraint_violations.sum(),
        "mean_steps": g.steps.mean().round(1),
        "mean_tokens": g.tokens.mean().round(0),
        "tokens_per_success": (g.tokens.sum() / g.success.sum().replace(0, float("nan"))).round(0),
        "mean_wall_s": g.wall_time_s.mean().round(1),
    })
    # completion_rate is pass@1. Over the k seeds of each task: pass@k = solved on at least one seed,
    # pass^k = solved on every seed (reliability).
    per_task = df.groupby(["split", "mode", "task_id"]).success.agg(["max", "min"]).groupby(["split", "mode"]).mean()
    t["pass_at_k"], t["pass_hat_k"] = per_task["max"].round(3), per_task["min"].round(3)
    return t.reset_index()


def paired(df: pd.DataFrame) -> pd.DataFrame:
    p = df.pivot_table(index=["split", "task_id", "seed"], columns="mode", values="success").dropna()
    rows = []
    for split, x in p.groupby(level="split"):
        b, h = x["baseline"], x["harness"]
        rows.append({"split": split, "pairs": len(x), "harness_only": int(((h == 1) & (b == 0)).sum()),
                     "baseline_only": int(((b == 1) & (h == 0)).sum()), "both": int(((b == 1) & (h == 1)).sum()),
                     "neither": int(((b == 0) & (h == 0)).sum())})
    return pd.DataFrame(rows)


def main():
    files = sorted(Path("results").glob("*.csv"))
    if not files:
        raise SystemExit("no results/*.csv yet: run python -m eval.run first")
    df = pd.concat(map(pd.read_csv, files), ignore_index=True)
    s, p = summarize(df), paired(df)
    per_task = df.pivot_table(index=["split", "task_id"], columns="mode", values="success", aggfunc="mean").round(2)
    reasons = (df[df.success == 0].assign(reason=df.failure_reason.fillna("").str.split(";"))
               .explode("reason").query("reason != ''").groupby(["mode", "reason"]).size().rename("count"))
    k = int(df.groupby(["split", "mode", "task_id"]).size().max())
    md = ["# Results", "", "Success is decided only by `sim/scorer.py` against final world state.",
          f"`completion_rate` is pass@1. With k = {k} seeds per task, `pass_at_k` is the share of tasks solved "
          "on at least one seed and `pass_hat_k` the share solved on every seed.", "",
          "## Summary", "", s.to_markdown(index=False), "", "## Paired outcomes (same task and seed)", "",
          p.to_markdown(index=False), "", "## Completion rate per task", "", per_task.to_markdown(), "",
          "## Failure reasons", "", reasons.reset_index().to_markdown(index=False), ""]
    Path("results/report.md").write_text("\n".join(md), encoding="utf-8")

    ax = s.pivot(index="split", columns="mode", values="completion_rate").plot.bar(rot=0, figsize=(6, 4))
    ax.set_ylabel("completion rate (scorer)")
    ax.set_ylim(0, 1)
    ax.set_title("Baseline vs harness: same model, tools, tasks and limits")
    plt.tight_layout()
    plt.savefig("results/success_rate.png", dpi=120)
    print("\n".join(md[:8]))


if __name__ == "__main__":
    main()
