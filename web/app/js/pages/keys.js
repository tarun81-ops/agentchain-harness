import { api } from "../api.js";
import { h, icon, toast, offlineBanner, truncate } from "../ui.js";
import { state, refreshKeys, ensureSelection } from "../state.js";

const STATUS = {
  working: { label: "Working", cls: "green", dot: "green" },
  connected: { label: "Connected", cls: "green", dot: "green" },
  error: { label: "Connection failed", cls: "red", dot: "red" },
  not_connected: { label: "Not connected", cls: "muted", dot: "muted" },
};

function providerLetter(name) {
  if (name.startsWith("OpenAI-compatible")) return "↗";
  if (name.startsWith("NVIDIA")) return "N";
  return name.trim().charAt(0).toUpperCase();
}

function statusCell(p) {
  const s = STATUS[p.status] || STATUS.not_connected;
  let detail = "";
  if (p.status === "error" && p.status_detail) detail = truncate(p.status_detail, 110);
  else if (p.built_in) detail = "From server .env";
  else if (p.status === "working" && p.latency_s != null) detail = `${p.latency_s}s response`;
  return h("div", {},
    h("span", { class: "status-cell " + s.cls }, h("span", { class: "dot " + s.dot }), s.label),
    detail ? h("span", { class: "status-detail", text: detail, title: p.status_detail || detail }) : null);
}

export function renderKeys(view, ctx) {
  const providers = state.keys?.providers || [];
  const catalog = state.keys?.catalog || {};
  const addable = state.keys?.addable || ["openai", "anthropic", "gemini", "openai_compatible"];

  const form = {
    provider: addable[0],
    model: catalog[addable[0]]?.default_model || "",
    apiKey: "",
    baseUrl: "",
  };

  // ---- table ----
  const rows = providers.map(p => {
    const actions = h("div", { class: "action-cell" });
    if (p.connected) {
      const testBtn = h("button", { class: "link-btn", type: "button", text: "Test" });
      testBtn.onclick = async () => {
        testBtn.disabled = true; testBtn.textContent = "Testing…";
        try {
          const r = await api("/api/keys/test", { provider: p.id });
          if (r.keys) state.keys = r.keys;
          if (r.ok) toast(`${p.name} connection works (${r.seconds}s).`, "ok");
          else toast(`${p.name}: ${r.error || "connection failed"}`, "error");
          ctx.rerender();
        } catch (e) { toast(e.message, "error"); testBtn.disabled = false; testBtn.textContent = "Test"; }
      };
      actions.append(testBtn);
      if (!p.built_in) {
        let armed = false, timer = null;
        const rm = h("button", { class: "link-btn danger-link", type: "button", text: "Remove" });
        rm.onclick = async () => {
          if (!armed) {
            armed = true; rm.textContent = "Confirm remove";
            timer = setTimeout(() => { armed = false; rm.textContent = "Remove"; }, 3000);
            return;
          }
          clearTimeout(timer);
          rm.disabled = true;
          try {
            const r = await api("/api/keys/remove", { provider: p.id });
            state.keys = r.keys; ensureSelection();
            toast(`${p.name} key removed.`, "ok");
            ctx.rerender();
          } catch (e) { toast(e.message, "error"); rm.disabled = false; rm.textContent = "Remove"; armed = false; }
        };
        actions.append(rm);
      }
    } else {
      const add = h("button", { class: "link-btn", type: "button", text: "Add key" });
      add.onclick = () => {
        form.provider = p.id;
        form.model = catalog[p.id]?.default_model || "";
        form.apiKey = ""; form.baseUrl = "";
        ctx.rerender();
        setTimeout(() => {
          document.getElementById("add-key")?.scrollIntoView({ behavior: "smooth", block: "start" });
          document.getElementById("key-input")?.focus();
        }, 0);
      };
      actions.append(add);
    }
    return h("tr", {},
      h("td", {}, h("div", { class: "provider-cell" },
        h("span", { class: "provider-avatar", text: providerLetter(p.name) }), p.name)),
      h("td", {}, h("span", { class: "key-mask", text: p.key || "—" })),
      h("td", {}, p.default_model ? h("span", { class: "mono", text: p.default_model }) : h("span", { class: "muted", text: "—" })),
      h("td", {}, statusCell(p)),
      h("td", {}, actions));
  });

  const table = h("div", { class: "table-card" },
    h("div", { class: "table-scroll" },
      h("table", {},
        h("thead", {}, h("tr", {}, ...["Provider", "Key", "Default Model", "Status", "Action"].map(t => h("th", { text: t })))),
        h("tbody", {}, ...(rows.length ? rows : [h("tr", {}, h("td", { colspan: 5, class: "empty-state", text: "No providers available." }))])))));

  // ---- add key form ----
  const providerSelect = h("select", { id: "key-provider", "aria-label": "Provider" },
    ...addable.map(pid => h("option", { value: pid, text: catalog[pid]?.name || pid })));
  providerSelect.value = form.provider;

  const modelInput = h("input", {
    id: "key-model", type: "text", value: form.model, autocomplete: "off",
    placeholder: "e.g. gpt-4.1", list: "model-suggestions",
  });
  const datalist = h("datalist", { id: "model-suggestions" });

  const keyInput = h("input", {
    id: "key-input", type: "password", value: "", autocomplete: "new-password",
    placeholder: "Paste your provider API key",
  });

  const baseInput = h("input", {
    id: "key-base-url", type: "url", value: "", autocomplete: "off",
    placeholder: "https://your-endpoint.example.com/v1",
  });
  const baseField = h("div", { class: "field full", hidden: true },
    h("label", { for: "key-base-url", text: "Base URL" }), baseInput,
    h("span", { class: "hint", text: "The OpenAI-compatible endpoint, usually ending in /v1." }));

  function syncProvider() {
    form.provider = providerSelect.value;
    const meta = catalog[form.provider] || {};
    const models = meta.models || [];
    datalist.replaceChildren(...models.map(m => h("option", { value: m })));
    modelInput.value = meta.default_model || "";
    modelInput.placeholder = meta.default_model || "Default model";
    baseField.hidden = !meta.needs_url;
    if (!meta.needs_url) baseInput.value = "";
  }
  providerSelect.onchange = syncProvider;
  syncProvider();
  modelInput.value = form.model || modelInput.value;

  const formStatus = h("span", { class: "form-status", role: "status" });
  const setStatus = (msg, cls = "") => { formStatus.className = "form-status " + cls; formStatus.textContent = msg; };

  function payload() {
    return {
      provider: providerSelect.value,
      model: modelInput.value.trim(),
      api_key: keyInput.value.trim(),
      base_url: baseInput.value.trim(),
    };
  }

  const testBtn = h("button", { class: "btn ghost", type: "button" }, icon("refresh", 14), "Test Connection");
  testBtn.onclick = async () => {
    const body = payload();
    if (!body.api_key) { setStatus("Enter an API key to test.", "error"); keyInput.focus(); return; }
    testBtn.disabled = true; setStatus("Testing the connection…");
    try {
      const r = await api("/api/keys/test", body);
      if (r.keys) state.keys = r.keys;
      if (r.ok) setStatus(`Connection works — ${r.model} replied in ${r.seconds}s.`, "ok");
      else setStatus(r.error || "Connection failed.", "error");
    } catch (e) { setStatus(e.message, "error"); }
    finally { testBtn.disabled = false; }
  };

  const saveBtn = h("button", { class: "btn", type: "button" }, "Save Key");
  saveBtn.onclick = async () => {
    const body = payload();
    if (!body.api_key) { setStatus("Enter an API key to save.", "error"); keyInput.focus(); return; }
    saveBtn.disabled = true; setStatus("Saving…");
    try {
      const r = await api("/api/keys", body);
      state.keys = r.keys; ensureSelection();
      toast("API key saved.", "ok");
      ctx.rerender();
    } catch (e) { setStatus(e.message, "error"); saveBtn.disabled = false; }
  };

  const addSection = h("div", { id: "add-key" },
    h("h2", { class: "section-title", text: "Add a Key" }),
    h("div", { class: "add-key" },
      h("div", { class: "form-grid" },
        h("div", { class: "field" }, h("label", { for: "key-provider", text: "Provider" }), providerSelect),
        h("div", { class: "field" }, h("label", { for: "key-model", text: "Default Model" }), modelInput, datalist),
        h("div", { class: "field" }, h("label", { for: "key-input", text: "API Key" }), keyInput),
        baseField),
      h("div", { class: "form-actions" }, testBtn, saveBtn, formStatus),
      h("div", { class: "security-note" }, icon("lock", 13), "Encrypted, used only for your runs, never shown again.")));

  view.replaceChildren(h("div", { class: "page" },
    state.backendError ? h("div", { style: "margin-bottom:16px" }, offlineBanner()) : null,
    h("div", { class: "page-head" },
      h("h1", { text: "API Keys" }),
      h("p", { text: "Your key lets the harness call your model for you. You pay your provider directly for the tokens used." })),
    h("h2", { class: "section-title", text: "Connected Models" }),
    table,
    addSection));
}
