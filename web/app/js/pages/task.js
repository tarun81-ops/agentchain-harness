import { api, openEvents } from "../api.js";
import { h, icon, toast, clear, fmtInrCompact, fmtTokens, fmtNum, fmtMoney, fmtWhen, truncate, offlineBanner } from "../ui.js";
import { state, refreshRecent } from "../state.js";

function modelLabel(spec) {
  if (spec.provider === "nvidia" && state.meta?.model?.name) return state.meta.model.name.replace(/^NVIDIA\s+/, "");
  return spec.model;
}

function statusPill(status) {
  const map = {
    queued: ["Queued", ""], running: ["Running", "accent"], done: ["Finished", "green"],
    cancelled: ["Cancelled", "amber"], error: ["Error", "red"],
  };
  const [label, cls] = map[status] || [status, ""];
  return h("span", { class: "pill " + cls }, h("span", { class: "dot " + (cls === "green" ? "green" : cls === "red" ? "red" : cls === "amber" ? "amber" : "accent") }), label);
}

function outcomeText(run) {
  if (!run) return "—";
  if (run.status === "running" || run.status === "queued") return "Running";
  if (run.status === "error") return "Error";
  if (run.status === "cancelled") return "Cancelled";
  if (run.success === true) return "Completed";
  if (run.success === false) return "Failed";
  if (run.claimed_success) return "Finished (unscored)";
  return "Stopped";
}

export function renderTask(view, ctx, id) {
  let doc = null;
  let es = null;
  let disposed = false;
  let activeTab = "checklist";
  let benchmark = null;
  const S = {
    spec: null, status: "queued", events: [], steps: [], checklist: null,
    usage: { tokens: 0, token_budget: 0, spent: 0, budget: null, blocked: 0, interventions: 0, steps: 0 },
    result: null, error: null, started: false,
  };

  const root = h("div", { class: "task-layout" });
  const main = h("div", { class: "task-main" });
  const side = h("aside", { class: "task-side" });
  view.replaceChildren(root);

  async function init() {
    try {
      doc = await api("/api/task?id=" + encodeURIComponent(id));
    } catch (e) {
      root.replaceChildren(h("div", { class: "task-main" }, h("div", { class: "task-main-inner" },
        h("div", { class: "banner error" }, icon("alert", 14), h("div", { text: "Could not open this task: " + e.message })),
        h("p", { style: "margin-top:14px" }, h("a", { class: "link-btn", href: "#/", text: "← Start a new task" })))));
      return;
    }
    if (disposed) return;
    S.spec = { ...doc.spec };
    S.status = doc.status;
    S.events = [...(doc.events || [])];
    for (const e of S.events) applyEvent(e, false);
    if (doc.result) { S.result = doc.result; applyResult(doc.result, false); }
    renderShell();
    if (doc.status === "running" || doc.status === "queued") watch();
    api("/api/summary").then(s => {
      benchmark = s;
      if (!disposed && activeTab === "compare") renderTab();
    }).catch(() => {});
  }

  function watch() {
    es = openEvents(`/api/task/events?id=${encodeURIComponent(id)}&from=${S.events.length}`);
    es.onmessage = m => {
      if (disposed) return;
      let e; try { e = JSON.parse(m.data); } catch { return; }
      if (e.i != null && e.i < S.events.length) return;
      S.events.push(e);
      applyEvent(e, true);
    };
    es.addEventListener("end", () => { es?.close(); es = null; refreshRecent().then(() => ctx.renderSidebar()).catch(() => {}); });
    es.onerror = () => {
      if (["done", "cancelled", "error"].includes(S.status)) { es?.close(); es = null; }
    };
  }

  function applyEvent(e, live) {
    switch (e.kind) {
      case "task_started":
        S.spec = { ...S.spec, ...e };
        S.usage.budget = e.budget_limit;
        S.usage.token_budget = e.token_budget;
        S.started = true;
        break;
      case "step":
        S.steps.push(e);
        S.usage.steps = Math.max(S.usage.steps, e.n || S.steps.length);
        break;
      case "usage":
        S.usage = { ...S.usage, ...e };
        break;
      case "checklist":
        S.checklist = { goal: e.goal, constraints: e.constraints || [], subgoals: e.subgoals || [], updates: e.updates || [] };
        break;
      case "summary":
        S.result = e;
        break;
      case "error":
        S.error = e.message;
        break;
      case "finished":
        S.status = e.status;
        break;
      default:
        break;
    }
    if (live) liveUpdate(e);
  }

  function applyResult(r, live) {
    S.usage = {
      ...S.usage,
      tokens: r.tokens ?? S.usage.tokens, token_budget: r.token_budget ?? S.usage.token_budget,
      spent: r.spent ?? S.usage.spent, budget: r.budget ?? S.usage.budget,
      blocked: r.blocked ?? S.usage.blocked, interventions: r.interventions ?? S.usage.interventions,
      steps: r.steps ?? S.usage.steps,
    };
  }

  // ---- live DOM refs ----
  let els = {};

  function renderShell() {
    const spec = S.spec;
    const modelChip = h("span", { class: "pill model-pill" },
      h("span", { class: "dot accent" }), h("span", { text: modelLabel(spec) }),
      h("span", { class: "muted", text: spec.provider === "nvidia" ? "NVIDIA" : (spec.provider_name || spec.provider) }));
    const keyChip = h("span", { class: "pill" }, h("span", { class: "dot green" }), "API key connected");
    const harnessChip = h("span", { class: "pill " + (spec.harness ? "accent" : "") },
      icon("shield", 13), "Harness " + (spec.harness ? "ON" : "OFF"));
    const statusSlot = h("span", {});
    const cancelBtn = h("button", { class: "btn ghost small", type: "button" }, icon("stop", 12), "Stop");
    cancelBtn.onclick = async () => {
      cancelBtn.disabled = true;
      try { await api("/api/tasks/cancel", { id }); toast("Stopping the agent…"); }
      catch (e) { toast(e.message, "error"); cancelBtn.disabled = false; }
    };
    els.statusSlot = statusSlot;
    els.cancelBtn = cancelBtn;

    const taskBox = h("div", { class: "task-box", text: spec.instruction });

    const execMeta = h("div", { class: "exec-meta" });
    const timeline = h("div", { class: "timeline" });
    const summarySlot = h("div", {});
    const errorSlot = h("div", {});

    const followInput = h("input", {
      type: "text", maxlength: 2000, placeholder: "Ask a follow-up or give a new task.",
      "aria-label": "Ask a follow-up or give a new task",
    });
    const followBtn = h("button", { class: "submit-btn", type: "button", "aria-label": "Send" }, icon("arrow-up", 15));
    async function followUp() {
      const text = followInput.value.trim();
      if (!text) { followInput.focus(); return; }
      followBtn.disabled = true;
      try {
        const { id: nid } = await api("/api/tasks/start", {
          instruction: text, provider: spec.provider, model: spec.model, harness: spec.harness,
        });
        location.hash = "#/task/" + nid;
      } catch (e) { followBtn.disabled = false; toast(e.message, "error"); }
    }
    followBtn.onclick = followUp;
    followInput.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); followUp(); } });
    const followup = h("div", { class: "followup" }, followInput, followBtn);

    const inner = h("div", { class: "task-main-inner" },
      h("div", { class: "task-top" }, modelChip, keyChip, harnessChip, h("span", { class: "spacer" }), cancelBtn),
      taskBox,
      h("div", { class: "exec-head" },
        h("h2", { text: "Execution" }),
        h("div", { class: "exec-meta" }, execMeta)),
      timeline, errorSlot, summarySlot, followup);

    // right panel
    const tabCheck = h("button", { class: "tab active", type: "button", role: "tab", text: "Checklist" });
    const tabCompare = h("button", { class: "tab", type: "button", role: "tab", text: "Compare" });
    const tabPanel = h("div", { class: "tab-panel" });
    const usageSlot = h("div", { class: "usage" });
    tabCheck.onclick = () => { activeTab = "checklist"; syncTabs(); renderTab(); };
    tabCompare.onclick = () => { activeTab = "compare"; syncTabs(); renderTab(); };
    function syncTabs() {
      tabCheck.classList.toggle("active", activeTab === "checklist");
      tabCompare.classList.toggle("active", activeTab === "compare");
    }
    side.replaceChildren(h("div", { class: "tabs", role: "tablist" }, tabCheck, tabCompare), tabPanel, usageSlot);

    els = { ...els, execMeta, timeline, summarySlot, errorSlot, tabPanel, usageSlot, followup };
    main.replaceChildren(inner);
    root.replaceChildren(main, side);

    renderStatus();
    renderTimeline();
    renderSummary();
    renderError();
    renderTab();
    renderUsage();
    renderFollowup();
  }

  function liveUpdate(e) {
    if (!els.timeline) return;
    if (e.kind === "step") {
      els.timeline.append(stepNode(e));
      if (S.status === "running" || S.status === "queued") els.timeline.append(thinkingNode());
      renderTimelineMeta();
    } else if (e.kind === "usage") {
      renderTimelineMeta();
      renderUsage();
      if (activeTab === "compare") renderTab();
    } else if (e.kind === "checklist") {
      if (activeTab === "checklist") renderTab();
    } else if (e.kind === "summary") {
      renderSummary();
      renderFollowup();
    } else if (e.kind === "error") {
      renderError();
    } else if (e.kind === "finished") {
      renderStatus();
      renderTimeline();
      renderFollowup();
      refreshRecent().then(() => ctx.renderSidebar()).catch(() => {});
    }
  }

  function renderStatus() {
    if (!els.statusSlot) return;
    els.statusSlot.replaceChildren(statusPill(S.status));
    if (els.cancelBtn) els.cancelBtn.hidden = !(S.status === "running" || S.status === "queued");
  }

  function thinkingNode() {
    return h("div", { class: "tl-thinking" }, h("span", { class: "spinner" }), "Working…");
  }

  function stepNode(e) {
    if (e.type === "harness") {
      return h("div", { class: "tl-item harness" },
        h("span", { class: "tl-icon" }, icon("shield", 15)),
        h("div", {}, h("div", { class: "tl-harness-label", text: "Harness stepped in" }),
          h("div", { class: "tl-text", text: e.text })));
    }
    const ic = e.type === "warning" ? "alert" : e.type === "error" ? "x" : "check";
    return h("div", { class: "tl-item " + (e.type || "success") },
      h("span", { class: "tl-icon" }, icon(ic, 15)),
      h("div", { class: "tl-text", text: e.text }));
  }

  function renderTimelineMeta() {
    if (!els.execMeta) return;
    const steps = S.steps.length;
    const interventions = S.usage.interventions || 0;
    els.execMeta.replaceChildren(
      h("span", {}, h("b", { text: String(steps) }), ` step${steps === 1 ? "" : "s"} completed`),
      h("span", { text: "·" }),
      h("span", {}, h("b", { text: String(interventions) }), ` harness intervention${interventions === 1 ? "" : "s"}`),
      els.statusSlot);
    renderStatus();
  }

  function renderTimeline() {
    if (!els.timeline) return;
    const box = clear(els.timeline);
    if (!S.steps.length) {
      box.append(h("div", { class: "tl-empty", text: (S.status === "running" || S.status === "queued") ? "The agent is getting started…" : "No steps were recorded." }));
    } else {
      for (const s of S.steps) box.append(stepNode(s));
    }
    if (S.status === "running" || S.status === "queued") box.append(thinkingNode());
    renderTimelineMeta();
  }

  function renderSummary() {
    if (!els.summarySlot) return;
    const r = S.result;
    if (!r) { clear(els.summarySlot); return; }
    let badge = null;
    if (r.scored) {
      badge = r.success ? h("span", { class: "pill green" }, icon("check", 12), "Verified")
        : h("span", { class: "pill red" }, icon("x", 12), "Check failed");
    } else {
      badge = h("span", { class: "pill" }, "Unscored task");
    }
    const bullets = (r.bullets || []).map(b => {
      const warn = /over budget|No bookings|No hall/i.test(b);
      return h("li", { class: warn ? "warn" : "" }, icon(warn ? "alert" : "check", 14), h("span", { text: b }));
    });
    els.summarySlot.replaceChildren(h("div", { class: "summary-card" },
      h("h3", {}, h("span", { text: r.title || "Done. Here's what I did:" }), badge),
      h("ul", {}, ...bullets),
      r.reason && !r.claimed_success ? h("p", { class: "summary-reason", text: "Stopped because: " + r.reason }) : null));
  }

  function renderError() {
    if (!els.errorSlot) return;
    if (!S.error) { clear(els.errorSlot); return; }
    els.errorSlot.replaceChildren(h("div", { class: "banner error", style: "margin-top:14px" }, icon("alert", 14), h("div", { text: S.error })));
  }

  function renderFollowup() {
    if (!els.followup) return;
    els.followup.hidden = false;
  }

  function renderUsage() {
    if (!els.usageSlot) return;
    const u = S.usage;
    const budget = u.budget;
    const spent = u.spent || 0;
    const tokens = u.tokens || 0;
    const tokenBudget = u.token_budget || 0;
    const blocked = u.blocked || 0;
    const steps = Math.max(S.steps.length, u.steps || 0);

    const row = (label, value, ratio, over, cls = "") => h("div", { class: "usage-row" },
      h("div", { class: "usage-top" },
        h("span", { class: "label", text: label }),
        h("span", { class: "value" + (over ? " over" : ""), text: value })),
      h("div", { class: "bar" }, h("span", {
        class: (over ? "over " : "") + cls,
        style: `width:${Math.max(0, Math.min(100, (ratio || 0) * 100))}%`,
      })));

    const budgetValue = budget == null ? "No budget set" : `${fmtInrCompact(spent)} / ${fmtInrCompact(budget)}`;
    const tokenValue = tokenBudget ? `${fmtTokens(tokens)} / ${fmtTokens(tokenBudget)}` : fmtTokens(tokens);
    const blockedRatio = blocked ? Math.min(1, blocked / Math.max(1, steps)) : 0;

    els.usageSlot.replaceChildren(
      h("div", { class: "usage-title", text: "Usage" }),
      row("Budget usage", budgetValue, budget ? spent / budget : 0, budget != null && spent > budget),
      row("Token usage", tokenValue, tokenBudget ? tokens / tokenBudget : 0, tokenBudget > 0 && tokens > tokenBudget),
      row("Repeated actions blocked", String(blocked), blockedRatio, false));
  }

  function renderTab() {
    if (!els.tabPanel) return;
    const panel = clear(els.tabPanel);
    if (activeTab === "checklist") renderChecklist(panel);
    else renderCompare(panel);
  }

  function renderChecklist(panel) {
    const spec = S.spec;
    const c = S.checklist;
    const goal = c?.goal || spec.instruction;
    panel.append(h("div", { class: "side-label-sm", text: "Your goal" }));
    panel.append(h("p", { class: "goal-text", text: goal }));

    if (!spec.harness) {
      panel.append(h("p", { class: "side-note", text: "Harness is off for this run, so no checklist is being pinned or tracked. Turn Harness on for a new task to see requirements update live." }));
      return;
    }
    if (!c) {
      panel.append(h("p", { class: "side-note", text: "Planning the task and building the checklist…" }));
      return;
    }
    if (c.subgoals?.length) {
      panel.append(h("ul", { class: "checklist" }, ...c.subgoals.map(s => {
        const done = s.status === "done";
        return h("li", { class: "check-item " + (done ? "done" : "pending") },
          done ? icon("check-circle", 15) : h("span", { class: "empty-check" }),
          h("span", { class: "check-text", text: s.text }));
      })));
    }
    if (c.constraints?.length) {
      panel.append(h("div", { class: "rules" },
        h("div", { class: "side-label-sm", text: "Rules pinned" }),
        ...c.constraints.map(rule => h("div", { class: "rule-item" }, icon("shield", 13), h("span", { text: rule })))));
    }
    if (c.updates?.length) {
      for (const u of c.updates.slice(-2)) {
        panel.append(h("div", { class: "update-note" }, h("b", { text: "Requirement updated" }), u));
      }
    }
  }

  function sideStats(run) {
    if (!run) return null;
    return {
      status: run.status,
      success: run.success ?? null,
      claimed_success: run.claimed_success ?? run.claimed ?? false,
      steps: run.steps ?? null,
      tokens: run.tokens ?? null,
      interventions: run.interventions ?? null,
      blocked: run.blocked ?? null,
      duplicates: run.duplicates ?? null,
    };
  }

  function currentSide() {
    const r = S.result;
    return {
      status: S.status,
      success: r ? r.success : null,
      claimed_success: r ? r.claimed_success : false,
      steps: S.steps.length || S.usage.steps || 0,
      tokens: S.usage.tokens || 0,
      interventions: S.usage.interventions || 0,
      blocked: S.usage.blocked || 0,
      duplicates: r ? r.duplicates : null,
    };
  }

  function renderCompare(panel) {
    const spec = S.spec;
    const same = (state.recent || []).filter(r => r.spec.instruction === spec.instruction);
    const cur = currentSide();
    const otherHarness = same.find(r => r.spec.harness && r.id !== id && r.status === "done");
    const otherBaseline = same.find(r => !r.spec.harness && r.id !== id && r.status === "done");
    const withH = spec.harness ? cur : sideStats(otherHarness?.result ? { ...otherHarness.result, status: otherHarness.status } : null);
    const withoutH = !spec.harness ? cur : sideStats(otherBaseline?.result ? { ...otherBaseline.result, status: otherBaseline.status } : null);

    const fmt = v => v == null ? "—" : String(v);
    const row = (label, a, b) => h("tr", {}, h("td", { text: label }), h("td", { text: fmt(a) }), h("td", { text: fmt(b) }));
    panel.append(h("table", { class: "compare-table" },
      h("thead", {}, h("tr", {}, h("th", { text: "" }), h("th", { text: "Harness" }), h("th", { text: "Baseline" }))),
      h("tbody", {},
        row("Outcome", withH ? outcomeText(withH) : "—", withoutH ? outcomeText(withoutH) : "—"),
        row("Steps", withH?.steps, withoutH?.steps),
        row("Tokens", withH?.tokens, withoutH?.tokens),
        row("Interventions", withH?.interventions, withoutH?.interventions),
        row("Blocked actions", withH?.blocked, withoutH?.blocked),
        row("Duplicates", withH?.duplicates, withoutH?.duplicates))));

    const actions = h("div", { class: "compare-actions" });
    const missing = spec.harness ? (withoutH ? null : false) : (withH ? null : true);
    if (missing !== null) {
      const wantHarness = missing;
      const btn = h("button", { class: "btn ghost small", type: "button" },
        icon("compare", 13), wantHarness ? "Run this task with the harness" : "Run this task without the harness");
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const { id: nid } = await api("/api/tasks/start", {
            instruction: spec.instruction, provider: spec.provider, model: spec.model, harness: wantHarness,
          });
          location.hash = "#/task/" + nid;
        } catch (e) { btn.disabled = false; toast(e.message, "error"); }
      };
      actions.append(btn);
    }
    panel.append(actions);

    panel.append(h("div", { class: "compare-note" },
      h("div", { class: "side-label-sm", text: "Committed benchmark" }),
      ...(benchmark?.summary?.length ? (() => {
        const split = benchmark.summary.find(r => r.split === "dev")?.split || benchmark.summary[0].split;
        const H = benchmark.summary.find(r => r.split === split && r.mode === "harness");
        const B = benchmark.summary.find(r => r.split === split && r.mode === "baseline");
        if (!H || !B) return [h("p", { class: "side-note", text: "No paired benchmark data yet." })];
        const line = (label, a, b) => h("div", { class: "row" }, h("span", { text: label }), h("b", { text: `${a} vs ${b}` }));
        return [
          h("div", { class: "bench-mini" },
            line("Completed", `${Math.round((H.completion_rate || 0) * 100)}%`, `${Math.round((B.completion_rate || 0) * 100)}%`),
            line("False DONE", H.false_successes, B.false_successes),
            line("Duplicates", H.duplicate_side_effects, B.duplicate_side_effects)),
          h("p", { class: "side-note", text: `${split} split · ${H.runs} runs each · harness vs baseline` }),
        ];
      })() : [h("p", { class: "side-note", text: "No committed benchmark results yet." })])));
  }

  init();
  return () => { disposed = true; es?.close(); es = null; };
}
