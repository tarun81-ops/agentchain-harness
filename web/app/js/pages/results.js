import { api } from "../api.js";
import { h, icon, pct, fmtNum, fmtTokens, fmtWhen, truncate, offlineBanner, fmtInrCompact } from "../ui.js";
import { state, refreshRecent } from "../state.js";

function miniBars(hVal, bVal, fmt) {
  const max = Math.max(hVal || 0, bVal || 0, 1e-9);
  const row = (label, v, cls) => h("div", { class: "mini-bar-row" },
    h("span", { text: label }),
    h("div", { class: "bar" }, h("span", { class: cls, style: `width:${Math.max(0, Math.min(100, (v || 0) / max * 100))}%` })),
    h("span", { class: "n", text: fmt(v || 0) }));
  return h("div", { class: "mini-bars" }, row("Harness", hVal, "harness"), row("Baseline", bVal, "baseline"));
}

function statCard(title, value, sub, bars, tone = "") {
  return h("div", { class: "stat-card" },
    h("div", { class: "k", text: title }),
    h("div", { class: "v " + tone, text: value }),
    sub ? h("div", { class: "s", text: sub }) : null,
    bars || null);
}

function outcome(run) {
  if (run.status === "running" || run.status === "queued") return ["Running", "accent"];
  if (run.status === "error") return ["Error", "red"];
  if (run.status === "cancelled") return ["Cancelled", "amber"];
  if (run.result?.success === true) return ["Completed", "green"];
  if (run.result?.success === false) return ["Failed", "red"];
  if (run.result?.claimed_success) return ["Finished", "green"];
  return ["Stopped", "amber"];
}

function runStatus(run) {
  if (run.status === "running" || run.status === "queued") return ["Running", "accent"];
  if (run.status === "error") return ["Error", "red"];
  if (run.status === "cancelled") return ["Cancelled", "amber"];
  return ["Finished", "green"];
}

export function renderResults(view, ctx) {
  const body = h("div", { class: "page" });
  view.replaceChildren(body);
  body.append(h("div", { class: "page-head" },
    h("h1", { text: "Results Dashboard" }),
    h("p", { text: "How effectively the agent completes tasks with and without the harness, plus every task you have run here." })));

  const content = h("div", {});
  body.append(content);
  if (state.backendError) content.append(h("div", { style: "margin-top:18px" }, offlineBanner()));

  const cardsSlot = h("div", {});
  const runsSlot = h("div", { style: "margin-top:32px" });
  content.append(cardsSlot, runsSlot);

  (async () => {
    let summary = null;
    try {
      const [s, recent] = await Promise.all([api("/api/summary"), refreshRecent()]);
      summary = s;
      state.recent = recent;
      ctx.renderSidebar();
    } catch (e) {
      content.prepend(h("div", { class: "banner error", style: "margin-top:18px" }, icon("alert", 14), h("div", { text: e.message })));
      return;
    }
    if (!view.contains(body)) return;

    // ---- committed benchmark cards ----
    const rows = summary.summary || [];
    const split = rows.find(r => r.split === "dev")?.split || rows[0]?.split;
    const H = rows.find(r => r.split === split && r.mode === "harness");
    const B = rows.find(r => r.split === split && r.mode === "baseline");
    if (H && B) {
      const cards = h("div", { class: "cards" },
        statCard("Tasks completed", pct(H.completion_rate), `Baseline ${pct(B.completion_rate)} · ${H.runs} runs each`,
          miniBars(H.completion_rate, B.completion_rate, v => Math.round(v * 100) + "%"),
          H.completion_rate >= B.completion_rate ? "green" : "red"),
        statCard("False “done” claims", String(H.false_successes), `Baseline ${B.false_successes} · lower is better`,
          miniBars(H.false_successes, B.false_successes, String),
          H.false_successes <= B.false_successes ? "green" : "red"),
        statCard("Duplicate actions", String(H.duplicate_side_effects), `Baseline ${B.duplicate_side_effects} · lower is better`,
          miniBars(H.duplicate_side_effects, B.duplicate_side_effects, String),
          H.duplicate_side_effects <= B.duplicate_side_effects ? "green" : "red"),
        statCard("Reliable on every try", pct(H.pass_hat_k), `Baseline ${pct(B.pass_hat_k)} · solved on all seeds`,
          miniBars(H.pass_hat_k, B.pass_hat_k, v => Math.round(v * 100) + "%"),
          H.pass_hat_k >= B.pass_hat_k ? "green" : "red"));
      cardsSlot.append(cards);
    } else {
      cardsSlot.append(h("div", { class: "banner", style: "margin-top:22px" }, icon("info", 14),
        h("div", {}, "No committed benchmark results yet. Run ", h("code", { text: "python -m eval.run --split dev" }), " to generate them.")));
    }

    // ---- your runs ----
    const recent = state.recent || [];
    const runRows = recent.map(r => {
      const [label, cls] = runStatus(r);
      const [outLabel, outCls] = outcome(r);
      const res = r.result || {};
      const spec = r.spec || {};
      const tr = h("tr", { class: "click", tabindex: 0, style: "cursor:pointer" },
        h("td", { class: "wrap", style: "max-width:280px" },
          h("div", { style: "font-weight:500", text: truncate(spec.instruction || spec.label || "Task", 70) }),
          h("div", { class: "muted", style: "font-size:11px;margin-top:2px", text: fmtWhen(r.created) })),
        h("td", {}, h("span", { class: "mono", style: "font-size:11.5px", text: spec.model || "—" })),
        h("td", {}, h("span", { class: "pill " + (spec.harness ? "accent" : ""), style: "height:22px;font-size:10.5px", text: spec.harness ? "ON" : "OFF" })),
        h("td", {}, h("span", { class: "status-cell " + (cls === "green" ? "green" : cls === "red" ? "red" : "") }, h("span", { class: "dot " + cls }), label)),
        h("td", {}, h("span", { class: "status-cell " + (outCls === "green" ? "green" : outCls === "red" ? "red" : "") }, h("span", { class: "dot " + outCls }), outLabel)),
        h("td", { class: "mono" }, res.steps ?? "—"),
        h("td", { class: "mono" }, res.interventions ?? "—"),
        h("td", { class: "mono" }, res.tokens != null ? fmtTokens(res.tokens) : "—"),
        h("td", { class: "mono" }, res.budget != null ? `${fmtInrCompact(res.spent || 0)} / ${fmtInrCompact(res.budget)}` : "—"));
      const open = () => { location.hash = "#/task/" + r.id; };
      tr.onclick = open;
      tr.onkeydown = e => { if (e.key === "Enter") open(); };
      return tr;
    });
    runsSlot.replaceChildren(
      h("h2", { class: "section-title", style: "margin-top:0", text: "Your runs" }),
      h("div", { class: "table-card" }, h("div", { class: "table-scroll" },
        h("table", {},
          h("thead", {}, h("tr", {}, ...["Task", "Model", "Harness", "Status", "Outcome", "Steps", "Interventions", "Tokens", "Budget"].map(t => h("th", { text: t })))),
          h("tbody", {}, ...(runRows.length ? runRows : [h("tr", {}, h("td", { colspan: 9, class: "empty-state", text: "No tasks yet. Start one from New Task." }))]))))));

    // ---- committed benchmark table ----
    const benchRows = rows.map(r => h("tr", {},
      h("td", { text: r.split }),
      h("td", {}, h("span", { class: "pill " + (r.mode === "harness" ? "accent" : ""), style: "height:22px;font-size:10.5px", text: r.mode })),
      h("td", { class: "mono" }, r.runs),
      h("td", { class: "mono" }, pct(r.completion_rate)),
      h("td", { class: "mono" }, r.false_successes),
      h("td", { class: "mono" }, r.duplicate_side_effects),
      h("td", { class: "mono" }, r.mean_steps),
      h("td", { class: "mono" }, r.tokens_per_success != null ? fmtNum(r.tokens_per_success) : "—"),
      h("td", { class: "mono" }, r.mean_wall_s + "s")));
    content.append(
      h("h2", { class: "section-title", text: "Committed benchmark" }),
      h("div", { class: "table-card" }, h("div", { class: "table-scroll" },
        h("table", {},
          h("thead", {}, h("tr", {}, ...["Split", "Mode", "Runs", "Completion", "False DONE", "Duplicates", "Mean steps", "Tokens / success", "Mean time"].map(t => h("th", { text: t })))),
          h("tbody", {}, ...(benchRows.length ? benchRows : [h("tr", {}, h("td", { colspan: 9, class: "empty-state", text: "No committed results yet." }))]))))));

    const paired = summary.paired || [];
    if (paired.length) {
      const pairedRows = paired.map(r => h("tr", {},
        h("td", { text: r.split }),
        h("td", { class: "mono" }, r.pairs),
        h("td", { class: "mono" }, r.harness_only),
        h("td", { class: "mono" }, r.baseline_only),
        h("td", { class: "mono" }, r.both),
        h("td", { class: "mono" }, r.neither)));
      content.append(
        h("h2", { class: "section-title", text: "Paired outcomes" }),
        h("div", { class: "table-card" }, h("div", { class: "table-scroll" },
          h("table", {},
            h("thead", {}, h("tr", {}, ...["Split", "Pairs", "Harness only", "Baseline only", "Both", "Neither"].map(t => h("th", { text: t })))),
            h("tbody", {}, ...pairedRows)))));
    }
  })();
}
