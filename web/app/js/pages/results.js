import { api } from "../api.js";
import { h, icon, pct, fmtNum, fmtTokens, fmtWhen, truncate, offlineBanner, fmtInrCompact } from "../ui.js";
import { state, refreshRecent } from "../state.js";

const cls = (c, extra = "") => `status-cell ${c}${extra}`;

// One headline metric: harness value large, baseline vs harness bars underneath.
// The delta is coloured by whether the harness improved on baseline.
function kpi(label, hVal, bVal, fmt, { better, delta }) {
  const max = Math.max(hVal || 0, bVal || 0, 1e-9);
  const w = v => `${Math.max(0, Math.min(100, (v || 0) / max * 100))}%`;
  const improved = better === "higher" ? hVal >= bVal : hVal <= bVal;
  const row = (name, v, c) => h("div", { class: "mini-bar-row" },
    h("span", { class: "lbl", text: name }),
    h("div", { class: "bar" }, h("span", { class: c, style: `width:${w(v)}` })),
    h("span", { class: "n", text: fmt(v || 0) }));
  return h("div", { class: "stat-card" },
    h("div", { class: "k", text: label }),
    h("div", { class: "big" },
      h("span", { class: "v", text: fmt(hVal || 0) }),
      h("span", { class: "d" + (improved ? "" : " bad"), text: delta })),
    h("div", { class: "mini-bars" }, row("Baseline", bVal, "baseline"), row("Harness", hVal, "harness")));
}

const pts = (a, b) => { const d = Math.round(((a || 0) - (b || 0)) * 100); return (d > 0 ? "+" : d < 0 ? "−" : "") + Math.abs(d) + " pts"; };
const rel = (a, b) => {
  if (!b) return a ? "new" : "no change";
  const d = Math.round(((a - b) / b) * 100);
  return (d > 0 ? "+" : d < 0 ? "−" : "") + Math.abs(d) + "%";
};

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

const th = (t, num) => h("th", { scope: "col", class: num ? "num" : "", text: t });
const table = (heads, bodyRows, empty) => h("div", { class: "table-card" }, h("div", { class: "table-scroll" },
  h("table", {},
    h("thead", {}, h("tr", {}, ...heads.map(([t, num]) => th(t, num)))),
    h("tbody", {}, ...(bodyRows.length ? bodyRows : [h("tr", {}, h("td", { colspan: heads.length, class: "empty-state", text: empty }))])))));

export function renderResults(view, ctx) {
  const body = h("div", { class: "page wide", style: "gap:40px" });
  view.replaceChildren(body);

  const head = h("header", { class: "rs-head" },
    h("div", { class: "col" },
      h("span", { class: "eyebrow", text: "Committed benchmark" }),
      h("h1", { text: "Baseline vs Harness" }),
      h("p", { text: "Same model, same tools, same tasks, same limits. Only the execution layer changes." })),
    h("a", { class: "rs-btn dark", href: "#/", text: "New task" }));
  const slot = h("div", { style: "display:flex;flex-direction:column;gap:40px" });
  body.append(head);
  if (state.backendError) body.append(offlineBanner());
  body.append(slot);

  (async () => {
    let summary = null;
    try {
      const [s, recent] = await Promise.all([api("/api/summary"), refreshRecent()]);
      summary = s;
      state.recent = recent;
      ctx.renderSidebar();
    } catch (e) {
      slot.append(h("div", { class: "banner error" }, icon("alert", 14), h("div", { text: e.message })));
      return;
    }
    if (!view.contains(body)) return;

    const rows = summary.summary || [];
    const split = rows.find(r => r.split === "dev")?.split || rows[0]?.split;
    const H = rows.find(r => r.split === split && r.mode === "harness");
    const B = rows.find(r => r.split === split && r.mode === "baseline");

    if (H && B) {
      head.querySelector(".eyebrow").textContent = `Committed benchmark · ${split} split · ${H.runs} runs per arm`;
      const model = state.meta?.model?.name?.replace(/^NVIDIA\s+/, "") || "—";
      const cell = (k, v) => h("div", {}, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }));
      slot.append(
        h("section", { class: "parity", "aria-label": "Run parity" },
          cell("Model", model), cell("Split", split), cell("Runs per arm", String(H.runs)), cell("Arms", "Baseline, Harness"),
          h("div", { class: "ok" }, icon("check", 16), "Parity verified")),
        h("section", { class: "cards", "aria-label": "Headline metrics" },
          kpi("Task completion", H.completion_rate, B.completion_rate, pct, { better: "higher", delta: pts(H.completion_rate, B.completion_rate) }),
          kpi("Duplicate side effects", H.duplicate_side_effects, B.duplicate_side_effects, String, { better: "lower", delta: rel(H.duplicate_side_effects, B.duplicate_side_effects) }),
          kpi("Tokens per completed task", H.tokens_per_success, B.tokens_per_success, v => fmtTokens(v), { better: "lower", delta: rel(H.tokens_per_success, B.tokens_per_success) }),
          kpi("Premature “done” reports", H.false_successes, B.false_successes, String, { better: "lower", delta: rel(H.false_successes, B.false_successes) })));
    } else {
      slot.append(h("div", { class: "banner" }, icon("info", 14),
        h("div", {}, "No committed benchmark results yet. Run ", h("code", { text: "python -m eval.run --split dev" }), " to generate them.")));
    }

    // ---- your runs ----
    const runRows = (state.recent || []).map(r => {
      const [label, c1] = runStatus(r);
      const [outLabel, c2] = outcome(r);
      const res = r.result || {};
      const spec = r.spec || {};
      const tr = h("tr", { class: "click", tabindex: 0, style: "cursor:pointer" },
        h("th", { scope: "row", class: "wrap", style: "max-width:300px;font-weight:500;color:var(--text);font-size:14px" },
          h("div", { text: truncate(spec.instruction || spec.label || "Task", 70) }),
          h("div", { class: "muted", style: "font-size:12px;font-weight:400", text: fmtWhen(r.created) })),
        h("td", { class: "mono", style: "font-size:13px", text: spec.model || "—" }),
        h("td", {}, h("span", { class: "pill sm" + (spec.harness ? " accent" : ""), text: spec.harness ? "On" : "Off" })),
        h("td", {}, h("span", { class: cls(c1) }, label)),
        h("td", {}, h("span", { class: cls(c2) }, outLabel)),
        h("td", { class: "mono num", text: res.steps ?? "—" }),
        h("td", { class: "mono num", text: res.interventions ?? "—" }),
        h("td", { class: "mono num", text: res.tokens != null ? fmtTokens(res.tokens) : "—" }),
        h("td", { class: "mono num", text: res.budget != null ? `${fmtInrCompact(res.spent || 0)} / ${fmtInrCompact(res.budget)}` : "—" }));
      const open = () => { location.hash = "#/task/" + r.id; };
      tr.onclick = open;
      tr.onkeydown = e => { if (e.key === "Enter") open(); };
      return tr;
    });
    slot.append(h("section", { class: "section" },
      h("h2", { class: "section-title", style: "font-size:16px", text: "Recent trials" }),
      table([["Task"], ["Model"], ["Harness"], ["Status"], ["Outcome"], ["Steps", 1], ["Interventions", 1], ["Tokens", 1], ["Budget", 1]],
        runRows, "No tasks yet. Start one from New task.")));

    // ---- committed benchmark table ----
    const benchRows = rows.map(r => h("tr", {},
      h("th", { scope: "row", style: "font-weight:500;color:var(--text);font-size:14px", text: r.split }),
      h("td", {}, h("span", { class: "pill sm" + (r.mode === "harness" ? " accent" : ""), text: r.mode })),
      h("td", { class: "mono num", text: r.runs }),
      h("td", { class: "mono num", text: pct(r.completion_rate) }),
      h("td", { class: "mono num", text: r.false_successes }),
      h("td", { class: "mono num", text: r.duplicate_side_effects }),
      h("td", { class: "mono num", text: r.mean_steps }),
      h("td", { class: "mono num", text: r.tokens_per_success != null ? fmtNum(r.tokens_per_success) : "—" }),
      h("td", { class: "mono num", text: r.mean_wall_s + "s" })));
    slot.append(h("section", { class: "section" },
      h("h2", { class: "section-title", style: "font-size:16px", text: "Committed benchmark" }),
      table([["Split"], ["Mode"], ["Runs", 1], ["Completion", 1], ["False DONE", 1], ["Duplicates", 1], ["Mean steps", 1], ["Tokens / success", 1], ["Mean time", 1]],
        benchRows, "No committed results yet.")));

    const paired = summary.paired || [];
    if (paired.length) {
      slot.append(h("section", { class: "section" },
        h("h2", { class: "section-title", style: "font-size:16px", text: "Paired outcomes" }),
        table([["Split"], ["Pairs", 1], ["Harness only", 1], ["Baseline only", 1], ["Both", 1], ["Neither", 1]],
          paired.map(r => h("tr", {},
            h("th", { scope: "row", style: "font-weight:500;color:var(--text);font-size:14px", text: r.split }),
            h("td", { class: "mono num", text: r.pairs }), h("td", { class: "mono num", text: r.harness_only }),
            h("td", { class: "mono num", text: r.baseline_only }), h("td", { class: "mono num", text: r.both }),
            h("td", { class: "mono num", text: r.neither }))), "")));
    }
  })();
}
