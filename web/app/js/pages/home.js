import { api } from "../api.js";
import { h, icon, toast, modal, offlineBanner } from "../ui.js";
import { state, connectedModels, selectedProvider, defaultTaskTools, saveSelection, ensureSelection } from "../state.js";

const EXAMPLES = [
  { label: "Book an event within budget.", text: "Book a hall for 80 people on 2027-02-14, invite the confirmed speakers, and keep the total under ₹2,00,000." },
  { label: "Match invoices to payments.", text: "Match invoices to payments and flag any invoice that has no matching payment." },
  { label: "Research and compare prices.", text: "Research and compare prices for three options and recommend the best value." },
];

function modelLabel(sel) {
  if (!sel) return "No model selected";
  if (sel.provider === "nvidia" && state.meta?.model?.name) return state.meta.model.name.replace(/^NVIDIA\s+/, "");
  return sel.model;
}

function harnessEnabled() {
  return localStorage.getItem("harness.on") !== "0";
}

function openModelPicker(onPick) {
  const models = connectedModels();
  const body = h("div", {});
  if (!models.length) {
    body.append(h("div", { class: "banner" }, icon("key", 14),
      h("div", {}, "No model is connected yet. Add an API key to choose a model.")));
  } else {
    const groups = new Map();
    for (const m of models) {
      if (!groups.has(m.provider)) groups.set(m.provider, { name: m.providerName, items: [] });
      groups.get(m.provider).items.push(m);
    }
    for (const [, g] of groups) {
      body.append(h("div", { class: "model-group" },
        h("div", { class: "model-group-title" }, icon("check-circle", 13), g.name),
        ...g.items.map(m => {
          const sel = state.selected && state.selected.provider === m.provider && state.selected.model === m.model;
          return h("button", {
            class: "model-option" + (sel ? " selected" : ""), type: "button",
            onclick: () => { saveSelection({ provider: m.provider, model: m.model }); dlg.close(); onPick?.(); },
          }, h("span", { text: modelLabel(m) }), h("span", { class: "mono", text: m.provider === "nvidia" ? "server key" : m.model }));
        })));
    }
  }
  const dlg = modal("Change model", body,
    h("button", { class: "link-btn", type: "button", onclick: () => { dlg.close(); location.hash = "#/keys"; } }, "Manage API keys"));
}

export function renderHome(view, ctx) {
  const sel = ensureSelection();
  const provider = selectedProvider();
  const tools = defaultTaskTools();
  let harnessOn = harnessEnabled();

  const modelChip = h("button", { class: "model-chip", type: "button", title: "Change model", onclick: () => openModelPicker(() => ctx.rerender()) },
    h("span", { class: "dot " + (sel ? "accent" : "muted") }),
    h("span", { text: modelLabel(sel) }),
    sel ? h("span", { class: "provider", text: sel.provider === "nvidia" ? "NVIDIA" : (provider?.name || sel.provider) }) : null,
    icon("chevron-down", 13));

  const keyState = (() => {
    if (!sel || !provider) return h("span", { class: "key-state" }, h("span", { class: "dot amber" }), "No API key", h("a", { href: "#/keys", text: "Connect" }));
    if (provider.status === "error") return h("span", { class: "key-state" }, h("span", { class: "dot red" }), "Connection problem", h("a", { href: "#/keys", text: "Fix" }));
    return h("span", { class: "key-state" }, h("span", { class: "dot green" }), "API key connected");
  })();

  const top = h("div", { class: "home-top" },
    modelChip, keyState, h("span", { class: "spacer" }),
    h("button", { class: "btn ghost small", type: "button", onclick: () => openModelPicker(() => ctx.rerender()) }, "Change model"));

  const textarea = h("textarea", {
    id: "task-input", rows: 3, maxlength: 2000,
    placeholder: "Describe a task, e.g. book a hall for 80 people under ₹2 lakh and invite the confirmed speakers.",
    "aria-label": "Describe a task",
  });

  const toolsPop = h("div", { class: "tools-pop", hidden: true },
    h("div", { class: "tools-title", text: `${tools.length} tools available` }),
    h("ul", {}, ...tools.map(t => h("li", { text: t }))));
  const toolsPill = h("div", { class: "tools-pill" },
    h("button", { class: "pill pill-button", type: "button", "aria-expanded": "false",
      onclick: e => { toolsPop.hidden = !toolsPop.hidden; e.currentTarget.setAttribute("aria-expanded", String(!toolsPop.hidden)); } },
      icon("tools", 13), `${tools.length} tools`),
    toolsPop);

  const toggleState = h("span", { class: "state", text: harnessOn ? "ON" : "OFF" });
  const toggle = h("button", {
    class: "harness-toggle" + (harnessOn ? " on" : ""), type: "button", "aria-pressed": String(harnessOn),
    title: "Harness keeps the goal pinned, blocks repeats and checks the work before the agent says it's done",
    onclick: () => {
      harnessOn = !harnessOn;
      localStorage.setItem("harness.on", harnessOn ? "1" : "0");
      toggle.classList.toggle("on", harnessOn);
      toggle.setAttribute("aria-pressed", String(harnessOn));
      toggleState.textContent = harnessOn ? "ON" : "OFF";
    },
  }, icon("shield", 13), h("span", { text: "Harness" }), toggleState,
    h("span", { class: "track" }, h("span", { class: "knob" })));

  const submit = h("button", { class: "submit-btn", type: "button", "aria-label": "Start task", title: "Start task" },
    icon("arrow-up", 17));

  const composer = h("div", { class: "composer" },
    textarea,
    h("div", { class: "composer-foot" }, toolsPill, toggle, h("span", { class: "spacer" }), submit));

  const status = h("div", { class: "form-status", role: "status", style: "text-align:center;margin-top:10px" });

  async function start() {
    const instruction = textarea.value.trim();
    if (!instruction) { textarea.focus(); toast("Describe a task first.", "error"); return; }
    const s = state.selected;
    if (!s) { toast("Connect an API key first.", "error"); location.hash = "#/keys"; return; }
    submit.disabled = true;
    status.className = "form-status"; status.textContent = "Starting the agent…";
    try {
      const { id } = await api("/api/tasks/start", {
        instruction, provider: s.provider, model: s.model, harness: harnessOn,
      });
      location.hash = "#/task/" + id;
    } catch (e) {
      submit.disabled = false;
      status.className = "form-status error"; status.textContent = "";
      toast(e.message, "error");
    }
  }
  submit.onclick = start;
  textarea.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); start(); }
  });

  const examples = h("div", { class: "examples" },
    ...EXAMPLES.map(ex => h("button", {
      class: "example", type: "button",
      onclick: () => { textarea.value = ex.text; textarea.focus(); },
    }, ex.label)));

  const inner = h("div", { class: "home-inner" },
    h("h1", { text: "What should your agent do?" }),
    composer, status, examples,
    h("p", { class: "home-note", text: "The harness keeps the goal pinned, stops repeated actions and checks the work before your agent says it's done." }));

  view.replaceChildren(h("div", { class: "home" },
    top,
    h("div", { class: "home-center" },
      state.backendError ? h("div", { style: "width:100%;max-width:700px;margin-bottom:16px" }, offlineBanner()) : null,
      inner)));
  if (!state.selected) {
    status.className = "form-status error";
    status.textContent = "No model is connected. Add an API key to start.";
  }
  setTimeout(() => textarea.focus(), 0);
}
